//! Win32 Named Pipe Binary Framing & IPC Client for Caelus Desktop.
//!
//! Connects Tauri v2 / Rust native host to CaelusCoreService over the
//! secure local Win32 Named Pipe (`\\.\pipe\caelus-ipc-{user_sid}`).
//! Enforces the exact 16-byte binary header (`CAEL`) wire contract.

use std::collections::HashMap;
use std::io::Read;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

pub const MAGIC: [u8; 4] = *b"CAEL";
pub const PROTOCOL_VERSION: u16 = 1;
pub const HEADER_SIZE: usize = 16;
pub const MAX_PAYLOAD_SIZE: usize = 16 * 1024 * 1024; // 16 MB

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u16)]
pub enum FrameType {
    Request = 0x0001,
    Response = 0x0002,
    StreamDelta = 0x0003,
    StreamEnd = 0x0004,
    Heartbeat = 0x0005,
    Error = 0x0006,
    EventPush = 0x0007,
    ApprovalRequest = 0x0008,
    ApprovalResponse = 0x0009,
    CancelTurn = 0x000A,
}

impl FrameType {
    pub fn from_u16(val: u16) -> Result<Self, String> {
        match val {
            0x0001 => Ok(FrameType::Request),
            0x0002 => Ok(FrameType::Response),
            0x0003 => Ok(FrameType::StreamDelta),
            0x0004 => Ok(FrameType::StreamEnd),
            0x0005 => Ok(FrameType::Heartbeat),
            0x0006 => Ok(FrameType::Error),
            0x0007 => Ok(FrameType::EventPush),
            0x0008 => Ok(FrameType::ApprovalRequest),
            0x0009 => Ok(FrameType::ApprovalResponse),
            0x000A => Ok(FrameType::CancelTurn),
            other => Err(format!("Unknown FrameType: 0x{:04X}", other)),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Frame {
    pub version: u16,
    pub frame_type: FrameType,
    pub request_id: u32,
    pub payload: Vec<u8>,
}

impl Frame {
    pub fn new(frame_type: FrameType, request_id: u32, payload: Vec<u8>) -> Result<Self, String> {
        if payload.len() > MAX_PAYLOAD_SIZE {
            return Err(format!(
                "Payload size {} exceeds maximum limit {}",
                payload.len(),
                MAX_PAYLOAD_SIZE
            ));
        }
        Ok(Self {
            version: PROTOCOL_VERSION,
            frame_type,
            request_id,
            payload,
        })
    }

    pub fn serialize(&self) -> Vec<u8> {
        let mut buf = Vec::with_capacity(HEADER_SIZE + self.payload.len());
        // Bytes 0-3: Magic
        buf.extend_from_slice(&MAGIC);
        // Bytes 4-5: Version (Big-Endian)
        buf.extend_from_slice(&self.version.to_be_bytes());
        // Bytes 6-7: FrameType (Big-Endian)
        buf.extend_from_slice(&(self.frame_type as u16).to_be_bytes());
        // Bytes 8-11: Request ID (Big-Endian)
        buf.extend_from_slice(&self.request_id.to_be_bytes());
        // Bytes 12-15: Payload length (Big-Endian)
        buf.extend_from_slice(&(self.payload.len() as u32).to_be_bytes());
        // Payload
        buf.extend_from_slice(&self.payload);
        buf
    }

    pub fn parse_header(header_bytes: &[u8]) -> Result<(u16, FrameType, u32, u32), String> {
        if header_bytes.len() < HEADER_SIZE {
            return Err(format!(
                "Header too short: expected {} bytes, got {}",
                HEADER_SIZE,
                header_bytes.len()
            ));
        }

        if &header_bytes[0..4] != &MAGIC {
            return Err(format!(
                "Invalid frame magic: expected {:?}, got {:?}",
                MAGIC,
                &header_bytes[0..4]
            ));
        }

        let version = u16::from_be_bytes([header_bytes[4], header_bytes[5]]);
        if version != PROTOCOL_VERSION {
            return Err(format!("Unsupported protocol version: {}", version));
        }

        let ftype_val = u16::from_be_bytes([header_bytes[6], header_bytes[7]]);
        let frame_type = FrameType::from_u16(ftype_val)?;

        let request_id = u32::from_be_bytes([
            header_bytes[8],
            header_bytes[9],
            header_bytes[10],
            header_bytes[11],
        ]);

        let payload_len = u32::from_be_bytes([
            header_bytes[12],
            header_bytes[13],
            header_bytes[14],
            header_bytes[15],
        ]);

        if (payload_len as usize) > MAX_PAYLOAD_SIZE {
            return Err(format!(
                "Payload length {} exceeds safety limit {}",
                payload_len, MAX_PAYLOAD_SIZE
            ));
        }

        Ok((version, frame_type, request_id, payload_len))
    }

    pub fn read_from<R: Read>(reader: &mut R) -> Result<Self, String> {
        let mut header_buf = [0u8; HEADER_SIZE];
        reader
            .read_exact(&mut header_buf)
            .map_err(|e| format!("Failed to read frame header: {}", e))?;

        let (version, frame_type, request_id, payload_len) = Self::parse_header(&header_buf)?;

        let mut payload = vec![0u8; payload_len as usize];
        reader
            .read_exact(&mut payload)
            .map_err(|e| format!("Failed to read payload of {} bytes: {}", payload_len, e))?;

        Ok(Self {
            version,
            frame_type,
            request_id,
            payload,
        })
    }
}

#[cfg(target_os = "windows")]
mod win32_identity {
    use std::ffi::c_void;

    pub type HANDLE = *mut c_void;
    pub type BOOL = i32;
    pub type DWORD = u32;

    pub const TOKEN_QUERY: DWORD = 0x0008;
    pub const TOKEN_USER_CLASS: DWORD = 1; // TokenUser
    pub const ERROR_INSUFFICIENT_BUFFER: DWORD = 122;
    pub const ERROR_FILE_NOT_FOUND: DWORD = 2;
    pub const ERROR_PATH_NOT_FOUND: DWORD = 3;
    #[allow(dead_code)]
    pub const ERROR_PIPE_BUSY: DWORD = 231;

    #[repr(C)]
    pub struct SID_AND_ATTRIBUTES {
        pub sid: *mut c_void,
        pub attributes: DWORD,
    }

    #[repr(C)]
    pub struct TOKEN_USER {
        pub user: SID_AND_ATTRIBUTES,
    }

    #[link(name = "kernel32")]
    extern "system" {
        pub fn GetCurrentProcess() -> HANDLE;
        pub fn CloseHandle(h_object: HANDLE) -> BOOL;
        pub fn GetLastError() -> DWORD;
        pub fn LocalFree(h_mem: *mut c_void) -> *mut c_void;
        pub fn WaitNamedPipeW(lpNamedPipeName: *const u16, nTimeOut: DWORD) -> BOOL;
    }

    #[link(name = "advapi32")]
    extern "system" {
        pub fn OpenProcessToken(
            process_handle: HANDLE,
            desired_access: DWORD,
            token_handle: *mut HANDLE,
        ) -> BOOL;

        pub fn GetTokenInformation(
            token_handle: HANDLE,
            token_information_class: DWORD,
            token_information: *mut c_void,
            token_information_length: DWORD,
            return_length: *mut DWORD,
        ) -> BOOL;

        pub fn ConvertSidToStringSidW(
            sid: *mut c_void,
            string_sid: *mut *mut u16,
        ) -> BOOL;
    }
}

/// Resolves the authenticated Windows process user SID using native Win32 token inspection.
///
/// Uses `OpenProcessToken` and `GetTokenInformation(TokenUser)` to inspect the current process token
/// and converts the binary SID to string format using `ConvertSidToStringSidW`.
/// Fails closed if token inspection or conversion fails. Does not allow environment variables
/// or subprocess output to override the authenticated process identity.
pub fn get_current_user_sid() -> Result<String, String> {
    #[cfg(target_os = "windows")]
    {
        use std::ptr;
        use win32_identity::*;

        unsafe {
            let process_handle = GetCurrentProcess();
            let mut token_handle: HANDLE = ptr::null_mut();

            // 1. Obtain current process token with TOKEN_QUERY access
            if OpenProcessToken(process_handle, TOKEN_QUERY, &mut token_handle) == 0
                || token_handle.is_null()
            {
                let err = GetLastError();
                return Err(format!("OpenProcessToken failed with Windows error {}", err));
            }

            // 2. Query required buffer size for TokenUser
            let mut return_length: DWORD = 0;
            let res = GetTokenInformation(
                token_handle,
                TOKEN_USER_CLASS,
                ptr::null_mut(),
                0,
                &mut return_length,
            );

            let err = GetLastError();
            if res == 0 && err != ERROR_INSUFFICIENT_BUFFER {
                CloseHandle(token_handle);
                return Err(format!(
                    "GetTokenInformation size query failed with Windows error {}",
                    err
                ));
            }

            if return_length == 0 {
                CloseHandle(token_handle);
                return Err("GetTokenInformation returned 0 buffer size for TokenUser".to_string());
            }

            // 3. Retrieve TokenUser
            let mut buffer: Vec<u8> = vec![0u8; return_length as usize];
            if GetTokenInformation(
                token_handle,
                TOKEN_USER_CLASS,
                buffer.as_mut_ptr() as *mut _,
                return_length,
                &mut return_length,
            ) == 0
            {
                let err = GetLastError();
                CloseHandle(token_handle);
                return Err(format!("GetTokenInformation failed with Windows error {}", err));
            }

            // Close token handle promptly after reading
            CloseHandle(token_handle);

            let token_user = buffer.as_ptr() as *const TOKEN_USER;
            let sid_ptr = (*token_user).user.sid;
            if sid_ptr.is_null() {
                return Err("TOKEN_USER contained null SID pointer".to_string());
            }

            // 4. Convert SID into exact string format (e.g. S-1-5-21-...)
            let mut string_sid_ptr: *mut u16 = ptr::null_mut();
            if ConvertSidToStringSidW(sid_ptr, &mut string_sid_ptr) == 0 || string_sid_ptr.is_null()
            {
                let err = GetLastError();
                return Err(format!(
                    "ConvertSidToStringSidW failed with Windows error {}",
                    err
                ));
            }

            // 5. Read null-terminated UTF-16 string into Rust String
            let mut len = 0;
            while *string_sid_ptr.add(len) != 0 {
                len += 1;
            }
            let slice = std::slice::from_raw_parts(string_sid_ptr, len);
            let sid_str = String::from_utf16(slice)
                .map_err(|e| format!("Invalid UTF-16 in converted SID string: {}", e))?;

            // 6. Free the buffer allocated by ConvertSidToStringSidW
            LocalFree(string_sid_ptr as *mut _);

            if !sid_str.starts_with("S-1-") {
                return Err(format!("Invalid format for resolved SID: {}", sid_str));
            }

            Ok(sid_str)
        }
    }

    #[cfg(not(target_os = "windows"))]
    {
        Err("Win32 process token inspection is only supported on Windows".to_string())
    }
}

#[cfg(target_os = "windows")]
mod win32_pipe {
    use std::ffi::{c_void, OsStr};
    use std::os::windows::ffi::OsStrExt;
    use std::ptr;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::Mutex;

    pub type HANDLE = *mut c_void;
    pub type BOOL = i32;
    pub type DWORD = u32;

    pub const INVALID_HANDLE_VALUE: HANDLE = -1isize as HANDLE;
    pub const GENERIC_READ: DWORD = 0x8000_0000;
    pub const GENERIC_WRITE: DWORD = 0x4000_0000;
    pub const OPEN_EXISTING: DWORD = 3;
    pub const FILE_FLAG_OVERLAPPED: DWORD = 0x4000_0000;
    pub const ERROR_IO_PENDING: DWORD = 997;
    pub const WAIT_OBJECT_0: DWORD = 0;
    pub const INFINITE: DWORD = 0xFFFF_FFFF;

    #[repr(C)]
    #[allow(dead_code)]
    pub struct OVERLAPPED {
        pub internal: usize,
        pub internal_high: usize,
        pub offset: DWORD,
        pub offset_high: DWORD,
        pub h_event: HANDLE,
    }

    impl OVERLAPPED {
        pub fn with_event(h_event: HANDLE) -> Self {
            Self {
                internal: 0,
                internal_high: 0,
                offset: 0,
                offset_high: 0,
                h_event,
            }
        }
    }

    #[link(name = "kernel32")]
    extern "system" {
        pub fn CreateFileW(
            lpFileName: *const u16,
            dwDesiredAccess: DWORD,
            dwShareMode: DWORD,
            lpSecurityAttributes: *mut c_void,
            dwCreationDisposition: DWORD,
            dwFlagsAndAttributes: DWORD,
            hTemplateFile: HANDLE,
        ) -> HANDLE;

        pub fn ReadFile(
            hFile: HANDLE,
            lpBuffer: *mut c_void,
            nNumberOfBytesToRead: DWORD,
            lpNumberOfBytesRead: *mut DWORD,
            lpOverlapped: *mut OVERLAPPED,
        ) -> BOOL;

        pub fn WriteFile(
            hFile: HANDLE,
            lpBuffer: *const c_void,
            nNumberOfBytesToWrite: DWORD,
            lpNumberOfBytesWritten: *mut DWORD,
            lpOverlapped: *mut OVERLAPPED,
        ) -> BOOL;

        pub fn CreateEventW(
            lpEventAttributes: *mut c_void,
            bManualReset: BOOL,
            bInitialState: BOOL,
            lpName: *const u16,
        ) -> HANDLE;

        pub fn SetEvent(hEvent: HANDLE) -> BOOL;
        pub fn ResetEvent(hEvent: HANDLE) -> BOOL;
        pub fn WaitForMultipleObjects(
            nCount: DWORD,
            lpHandles: *const HANDLE,
            bWaitAll: BOOL,
            dwMilliseconds: DWORD,
        ) -> DWORD;
        pub fn GetOverlappedResult(
            hFile: HANDLE,
            lpOverlapped: *mut OVERLAPPED,
            lpNumberOfBytesTransferred: *mut DWORD,
            bWait: BOOL,
        ) -> BOOL;
        pub fn CancelIoEx(hFile: HANDLE, lpOverlapped: *mut OVERLAPPED) -> BOOL;
        pub fn CloseHandle(hObject: HANDLE) -> BOOL;
        pub fn GetLastError() -> DWORD;
    }

    struct EventGuard(HANDLE);
    impl EventGuard {
        fn new_manual() -> Result<Self, String> {
            unsafe {
                let h = CreateEventW(ptr::null_mut(), 1, 0, ptr::null());
                if h.is_null() {
                    Err(format!("CreateEventW failed with error {}", GetLastError()))
                } else {
                    Ok(Self(h))
                }
            }
        }
    }
    impl Drop for EventGuard {
        fn drop(&mut self) {
            if !self.0.is_null() {
                unsafe {
                    CloseHandle(self.0);
                }
            }
        }
    }

    pub struct PipeTransport {
        handle: HANDLE,
        shutdown_event: HANDLE,
        write_lock: Mutex<()>,
        closed: AtomicBool,
    }

    unsafe impl Send for PipeTransport {}
    unsafe impl Sync for PipeTransport {}

    impl Drop for PipeTransport {
        fn drop(&mut self) {
            unsafe {
                if !self.shutdown_event.is_null() {
                    CloseHandle(self.shutdown_event);
                }
                if !self.handle.is_null() && self.handle != INVALID_HANDLE_VALUE {
                    CloseHandle(self.handle);
                }
            }
        }
    }

    impl PipeTransport {
        pub fn open(pipe_name: &str) -> Result<Self, (Option<i32>, String)> {
            let wide: Vec<u16> = OsStr::new(pipe_name)
                .encode_wide()
                .chain(std::iter::once(0))
                .collect();
            unsafe {
                let mut handle = INVALID_HANDLE_VALUE;
                let mut last_err: DWORD = 0;
                for attempt in 0..20 {
                    handle = CreateFileW(
                        wide.as_ptr(),
                        GENERIC_READ | GENERIC_WRITE,
                        0,
                        ptr::null_mut(),
                        OPEN_EXISTING,
                        FILE_FLAG_OVERLAPPED,
                        ptr::null_mut(),
                    );
                    if handle != INVALID_HANDLE_VALUE && !handle.is_null() {
                        break;
                    }
                    last_err = GetLastError();
                    if (last_err == super::win32_identity::ERROR_PIPE_BUSY
                        || last_err == super::win32_identity::ERROR_FILE_NOT_FOUND)
                        && attempt < 19
                    {
                        let waited = super::win32_identity::WaitNamedPipeW(wide.as_ptr(), 150);
                        if waited == 0 {
                            std::thread::sleep(std::time::Duration::from_millis(25));
                        }
                        continue;
                    }
                    return Err((
                        Some(last_err as i32),
                        format!("CreateFileW failed with Windows error {}", last_err),
                    ));
                }
                if handle == INVALID_HANDLE_VALUE || handle.is_null() {
                    return Err((
                        Some(last_err as i32),
                        format!("CreateFileW failed with Windows error {}", last_err),
                    ));
                }
                let shutdown_event = CreateEventW(ptr::null_mut(), 1, 0, ptr::null());
                if shutdown_event.is_null() {
                    let err = GetLastError();
                    CloseHandle(handle);
                    return Err((
                        Some(err as i32),
                        format!("CreateEventW shutdown failed with Windows error {}", err),
                    ));
                }
                Ok(Self {
                    handle,
                    shutdown_event,
                    write_lock: Mutex::new(()),
                    closed: AtomicBool::new(false),
                })
            }
        }

        pub fn signal_shutdown(&self) {
            self.closed.store(true, Ordering::SeqCst);
            unsafe {
                SetEvent(self.shutdown_event);
            }
        }

        pub fn write_all(&self, data: &[u8]) -> Result<(), String> {
            let _guard = self.write_lock.lock().unwrap();
            if self.closed.load(Ordering::Acquire) {
                return Err("Pipe transport closed".to_string());
            }
            let ev = EventGuard::new_manual()?;
            let mut offset = 0usize;
            while offset < data.len() {
                if self.closed.load(Ordering::Acquire) {
                    return Err("Pipe transport closed during write".to_string());
                }
                let remaining = &data[offset..];
                let chunk_len = remaining.len().min(u32::MAX as usize) as DWORD;
                unsafe {
                    ResetEvent(ev.0);
                    let mut ov = OVERLAPPED::with_event(ev.0);
                    let mut written: DWORD = 0;
                    let ok = ReadWriteHelper::write(
                        self.handle,
                        remaining.as_ptr(),
                        chunk_len,
                        &mut written,
                        &mut ov,
                        self.shutdown_event,
                        5000,
                    )?;
                    if ok == 0 {
                        return Err("Zero-byte write on named pipe".to_string());
                    }
                    offset += ok as usize;
                }
            }
            Ok(())
        }

        pub fn read_frame(&self) -> Result<super::Frame, String> {
            let ev = EventGuard::new_manual()?;
            let mut header = [0u8; super::HEADER_SIZE];
            self.read_exact(&mut header, ev.0)?;
            let (version, frame_type, request_id, payload_len) =
                super::Frame::parse_header(&header)?;
            let mut payload = vec![0u8; payload_len as usize];
            if payload_len > 0 {
                self.read_exact(&mut payload, ev.0)?;
            }
            Ok(super::Frame {
                version,
                frame_type,
                request_id,
                payload,
            })
        }

        fn read_exact(&self, buf: &mut [u8], ev: HANDLE) -> Result<(), String> {
            let mut offset = 0usize;
            while offset < buf.len() {
                if self.closed.load(Ordering::Acquire) {
                    return Err("Pipe transport disconnected".to_string());
                }
                let remaining = &mut buf[offset..];
                let chunk_len = remaining.len().min(u32::MAX as usize) as DWORD;
                unsafe {
                    ResetEvent(ev);
                    let mut ov = OVERLAPPED::with_event(ev);
                    let mut n_read: DWORD = 0;
                    let ok = ReadFile(
                        self.handle,
                        remaining.as_mut_ptr() as *mut c_void,
                        chunk_len,
                        &mut n_read,
                        &mut ov,
                    );
                    if ok == 0 {
                        let err = GetLastError();
                        if err != ERROR_IO_PENDING {
                            return Err(format!("ReadFile failed with Windows error {}", err));
                        }
                        let handles = [ev, self.shutdown_event];
                        let wait = WaitForMultipleObjects(2, handles.as_ptr(), 0, INFINITE);
                        if wait == WAIT_OBJECT_0 {
                            let mut transferred: DWORD = 0;
                            if GetOverlappedResult(self.handle, &mut ov, &mut transferred, 1) == 0 {
                                let g_err = GetLastError();
                                return Err(format!("GetOverlappedResult(read) failed: {}", g_err));
                            }
                            if transferred == 0 {
                                return Err("Pipe closed (EOF)".to_string());
                            }
                            offset += transferred as usize;
                        } else {
                            CancelIoEx(self.handle, &mut ov);
                            let mut dummy: DWORD = 0;
                            let _ = GetOverlappedResult(self.handle, &mut ov, &mut dummy, 1);
                            return Err("Pipe read aborted on shutdown".to_string());
                        }
                    } else {
                        let mut transferred: DWORD = 0;
                        if GetOverlappedResult(self.handle, &mut ov, &mut transferred, 1) == 0 {
                            transferred = n_read;
                        }
                        if transferred == 0 {
                            return Err("Pipe closed (EOF)".to_string());
                        }
                        offset += transferred as usize;
                    }
                }
            }
            Ok(())
        }
    }

    struct ReadWriteHelper;
    impl ReadWriteHelper {
        unsafe fn write(
            handle: HANDLE,
            ptr: *const u8,
            len: DWORD,
            written: &mut DWORD,
            ov: &mut OVERLAPPED,
            shutdown_event: HANDLE,
            timeout_ms: DWORD,
        ) -> Result<DWORD, String> {
            let ok = WriteFile(handle, ptr as *const c_void, len, written, ov);
            if ok == 0 {
                let err = GetLastError();
                if err != ERROR_IO_PENDING {
                    return Err(format!("WriteFile failed with Windows error {}", err));
                }
                let handles = [ov.h_event, shutdown_event];
                let wait = WaitForMultipleObjects(2, handles.as_ptr(), 0, timeout_ms);
                if wait == WAIT_OBJECT_0 {
                    let mut transferred: DWORD = 0;
                    if GetOverlappedResult(handle, ov, &mut transferred, 1) == 0 {
                        let g_err = GetLastError();
                        return Err(format!("GetOverlappedResult(write) failed: {}", g_err));
                    }
                    return Ok(transferred);
                }
                CancelIoEx(handle, ov);
                let mut dummy: DWORD = 0;
                let _ = GetOverlappedResult(handle, ov, &mut dummy, 1);
                return Err(if wait == WAIT_OBJECT_0 + 1 {
                    "Pipe write aborted on shutdown".to_string()
                } else {
                    format!("Pipe write timed out or failed (wait={})", wait)
                });
            }
            let mut transferred: DWORD = 0;
            if GetOverlappedResult(handle, ov, &mut transferred, 1) == 0 {
                transferred = *written;
            }
            Ok(transferred)
        }
    }
}

#[cfg(not(target_os = "windows"))]
mod win32_pipe {
    use std::fs::{File, OpenOptions};
    use std::io::Write;
    use std::sync::Mutex;

    pub struct PipeTransport {
        file: Mutex<File>,
        reader: Mutex<File>,
    }

    impl PipeTransport {
        pub fn open(pipe_name: &str) -> Result<Self, (Option<i32>, String)> {
            let file = OpenOptions::new()
                .read(true)
                .write(true)
                .open(pipe_name)
                .map_err(|e| (e.raw_os_error(), format!("{}", e)))?;
            let reader = file
                .try_clone()
                .map_err(|e| (e.raw_os_error(), format!("{}", e)))?;
            Ok(Self {
                file: Mutex::new(file),
                reader: Mutex::new(reader),
            })
        }

        pub fn signal_shutdown(&self) {}

        pub fn write_all(&self, data: &[u8]) -> Result<(), String> {
            let mut f = self.file.lock().unwrap();
            f.write_all(data).map_err(|e| format!("Failed to write frame: {}", e))
        }

        pub fn read_frame(&self) -> Result<super::Frame, String> {
            let mut r = self.reader.lock().unwrap();
            super::Frame::read_from(&mut *r)
        }
    }
}

pub type PushCallback = Arc<dyn Fn(Frame) + Send + Sync>;

#[derive(Default)]
struct ConnState {
    transport: Option<Arc<win32_pipe::PipeTransport>>,
    reader_thread: Option<JoinHandle<()>>,
}

pub struct CaelusIpcClient {
    pipe_name: String,
    conn_state: Arc<Mutex<ConnState>>,
    connect_lock: Mutex<()>,
    pending_rpc: Arc<Mutex<HashMap<u32, mpsc::Sender<Frame>>>>,
    push_handler: Arc<Mutex<Option<PushCallback>>>,
    reader_active: Arc<Mutex<bool>>,
    req_counter: AtomicU32,
}

impl CaelusIpcClient {
    /// Attempts to construct a new Caelus IPC client, failing closed if SID resolution fails.
    pub fn try_new(custom_pipe: Option<String>) -> Result<Self, String> {
        let pipe_name = match custom_pipe {
            Some(p) => p,
            None => {
                let sid = get_current_user_sid()?;
                format!(r"\\.\pipe\caelus-ipc-{}", sid)
            }
        };

        Ok(Self {
            pipe_name,
            conn_state: Arc::new(Mutex::new(ConnState::default())),
            connect_lock: Mutex::new(()),
            pending_rpc: Arc::new(Mutex::new(HashMap::new())),
            push_handler: Arc::new(Mutex::new(None)),
            reader_active: Arc::new(Mutex::new(false)),
            req_counter: AtomicU32::new(1),
        })
    }

    pub fn set_push_handler<F>(&self, handler: F)
    where
        F: Fn(Frame) + Send + Sync + 'static,
    {
        let mut lock = self.push_handler.lock().unwrap();
        *lock = Some(Arc::new(handler));
    }

    /// Constructs a new Caelus IPC client. Panics if native SID resolution fails (fail closed).
    pub fn new(custom_pipe: Option<String>) -> Self {
        Self::try_new(custom_pipe).unwrap_or_else(|err| {
            panic!(
                "Security violation: failed to resolve authenticated Windows process SID via OpenProcessToken: {}",
                err
            )
        })
    }

    /// Instantaneous probe checking if the named pipe server instance exists without blocking.
    /// Handles the race between pipe availability checks and connection attempts.
    pub fn probe_pipe_exists(&self) -> bool {
        #[cfg(target_os = "windows")]
        {
            use std::ffi::OsStr;
            use std::os::windows::ffi::OsStrExt;
            use win32_identity::*;

            let wide: Vec<u16> = OsStr::new(&self.pipe_name)
                .encode_wide()
                .chain(std::iter::once(0))
                .collect();

            unsafe {
                let res = WaitNamedPipeW(wide.as_ptr(), 0);
                if res != 0 {
                    return true;
                }
                let err = GetLastError();
                if err == ERROR_FILE_NOT_FOUND || err == ERROR_PATH_NOT_FOUND {
                    false
                } else {
                    // ERROR_PIPE_BUSY, ERROR_ACCESS_DENIED, etc. mean the pipe server exists!
                    true
                }
            }
        }
        #[cfg(not(target_os = "windows"))]
        {
            std::path::Path::new(&self.pipe_name).exists()
        }
    }

    pub fn connect(&self, timeout: Duration) -> Result<(), String> {
        if self.conn_state.lock().unwrap().transport.is_some() {
            return Ok(());
        }
        let _connect_guard = self.connect_lock.lock().unwrap();
        if self.conn_state.lock().unwrap().transport.is_some() {
            return Ok(());
        }

        let mut last_err = String::new();
        let start = Instant::now();
        while start.elapsed() < timeout {
            match win32_pipe::PipeTransport::open(&self.pipe_name) {
                Ok(tp) => {
                    let tp = Arc::new(tp);
                    let reader_tp = Arc::clone(&tp);
                    let state_ref = Arc::clone(&self.conn_state);
                    let pending_ref = Arc::clone(&self.pending_rpc);
                    let push_ref = Arc::clone(&self.push_handler);
                    let active_ref = Arc::clone(&self.reader_active);
                    *active_ref.lock().unwrap() = true;
                    let handle = std::thread::Builder::new()
                        .name("caelus-ipc-reader".to_string())
                        .spawn(move || {
                            loop {
                                match reader_tp.read_frame() {
                                    Ok(frame) => {
                                        if matches!(
                                            frame.frame_type,
                                            FrameType::ApprovalRequest | FrameType::EventPush
                                        ) {
                                            let cb = push_ref.lock().unwrap().clone();
                                            if let Some(handler) = cb {
                                                handler(frame);
                                            }
                                            continue;
                                        }
                                        let sender = {
                                            let map = pending_ref.lock().unwrap();
                                            map.get(&frame.request_id).cloned()
                                        };
                                        if let Some(tx) = sender {
                                            let _ = tx.send(frame);
                                        }
                                    }
                                    Err(_) => {
                                        let mut guard = state_ref.lock().unwrap();
                                        if let Some(cur) = guard.transport.as_ref() {
                                            if Arc::ptr_eq(cur, &reader_tp) {
                                                guard.transport = None;
                                            }
                                        }
                                        *active_ref.lock().unwrap() = false;
                                        let mut map = pending_ref.lock().unwrap();
                                        map.clear();
                                        break;
                                    }
                                }
                            }
                        })
                        .ok();
                    let mut st = self.conn_state.lock().unwrap();
                    st.transport = Some(tp);
                    st.reader_thread = handle;
                    return Ok(());
                }
                Err((raw_os_err, err_msg)) => {
                    last_err = err_msg;
                    // Fast path: if pipe doesn't exist and timeout is short or probe says absent, break early
                    if raw_os_err == Some(2) && !self.probe_pipe_exists() && timeout < Duration::from_millis(500) {
                        break;
                    }
                    std::thread::sleep(Duration::from_millis(50));
                }
            }
        }

        Err(format!(
            "Failed to connect to Caelus daemon at {} within {:?}: {}",
            self.pipe_name, timeout, last_err
        ))
    }

    pub fn is_connected(&self) -> bool {
        self.conn_state.lock().unwrap().transport.is_some()
    }

    pub fn disconnect(&self) {
        let (old_tp, join_handle) = {
            let mut st = self.conn_state.lock().unwrap();
            (st.transport.take(), st.reader_thread.take())
        };
        if let Some(tp) = old_tp {
            tp.signal_shutdown();
        }
        if let Some(h) = join_handle {
            if h.thread().id() != std::thread::current().id() {
                let _ = h.join();
            }
        }
    }

    pub fn call_rpc_with_timeout(
        &self,
        method: &str,
        params: serde_json::Value,
        connect_timeout: Duration,
    ) -> Result<serde_json::Value, String> {
        self.call_rpc_with_timeouts(method, params, connect_timeout, Duration::from_secs(10))
    }

    fn format_error_payload(prefix: &str, payload: &[u8]) -> String {
        if let Ok(err_json) = serde_json::from_slice::<serde_json::Value>(payload) {
            let msg = err_json.get("message").and_then(|m| m.as_str());
            let err = err_json.get("error").map(|e| e.to_string());
            match (err, msg) {
                (Some(e), Some(m)) => format!("{} ({}): {}", prefix, e, m),
                (_, Some(m)) => format!("{}: {}", prefix, m),
                (Some(e), None) => format!("{}: {}", prefix, e),
                (None, None) => format!("{}: {}", prefix, String::from_utf8_lossy(payload)),
            }
        } else {
            format!("{}: {}", prefix, String::from_utf8_lossy(payload))
        }
    }

    pub fn call_rpc_with_timeouts(
        &self,
        method: &str,
        params: serde_json::Value,
        connect_timeout: Duration,
        rpc_timeout: Duration,
    ) -> Result<serde_json::Value, String> {
        self.connect(connect_timeout)?;

        let req_id = self.req_counter.fetch_add(1, Ordering::SeqCst);
        let rpc_req = serde_json::json!({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params,
        });

        let payload_bytes = serde_json::to_vec(&rpc_req)
            .map_err(|e| format!("Serialization error: {}", e))?;

        let req_frame = Frame::new(FrameType::Request, req_id, payload_bytes)?;
        let serialized = req_frame.serialize();

        let (tx, rx) = mpsc::channel();
        {
            let mut map = self.pending_rpc.lock().unwrap();
            map.insert(req_id, tx);
        }

        let write_res = {
            let tp = self
                .conn_state
                .lock()
                .unwrap()
                .transport
                .clone()
                .ok_or_else(|| "Not connected".to_string())?;
            tp.write_all(&serialized).map_err(|e| {
                self.disconnect();
                format!("Failed to write to named pipe: {}", e)
            })
        };

        if let Err(e) = write_res {
            self.pending_rpc.lock().unwrap().remove(&req_id);
            return Err(e);
        }

        let deadline = Instant::now() + rpc_timeout;
        let resp_frame = loop {
            let now = Instant::now();
            if now >= deadline {
                self.pending_rpc.lock().unwrap().remove(&req_id);
                return Err(format!("Failed waiting for RPC response {}: timed out", req_id));
            }
            let remaining = deadline.saturating_duration_since(now);
            let frame = rx.recv_timeout(remaining).map_err(|e| {
                self.pending_rpc.lock().unwrap().remove(&req_id);
                format!("Failed waiting for RPC response {}: {}", req_id, e)
            })?;
            match frame.frame_type {
                FrameType::Heartbeat => continue,
                FrameType::Error => {
                    self.pending_rpc.lock().unwrap().remove(&req_id);
                    return Err(Self::format_error_payload("RPC Error", &frame.payload));
                }
                _ => break frame,
            }
        };
        self.pending_rpc.lock().unwrap().remove(&req_id);

        if resp_frame.request_id != req_id {
            return Err(format!(
                "Mismatched request ID: sent {}, received {}",
                req_id, resp_frame.request_id
            ));
        }

        let resp_json: serde_json::Value = serde_json::from_slice(&resp_frame.payload)
            .map_err(|e| format!("Failed to parse response JSON: {}", e))?;

        if let Some(err) = resp_json.get("error") {
            return Err(format!("RPC Error: {}", err));
        }

        Ok(resp_json.get("result").cloned().unwrap_or(serde_json::Value::Null))
    }

    pub fn call_rpc(&self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        self.call_rpc_with_timeout(method, params, Duration::from_secs(3))
    }

    pub fn health_check(&self) -> Result<serde_json::Value, String> {
        let sid = self.pipe_name.strip_prefix(r"\\.\pipe\caelus-ipc-").unwrap_or("");

        // Non-blocking offline fast path: if stream is not open and pipe server does not exist
        if !self.is_connected() && !self.probe_pipe_exists() {
            return Ok(serde_json::json!({
                "status": "quiescent",
                "user_sid": sid,
                "gateway_policy": "local_only",
                "mutex_held": false,
                "quarantine_mode": false,
                "quarantine_reason": "",
                "audit_ledger_locked": false,
                "version": "1.0.0"
            }));
        }

        // Pipe exists or was already open: attempt health check RPC with bounded timeout (200ms)
        match self.call_rpc_with_timeout("caelus.health_check", serde_json::json!({}), Duration::from_millis(200)) {
            Ok(val) => Ok(val),
            Err(_) => {
                Ok(serde_json::json!({
                    "status": "quiescent",
                    "user_sid": sid,
                    "gateway_policy": "local_only",
                    "mutex_held": false,
                    "quarantine_mode": false,
                    "quarantine_reason": "",
                    "audit_ledger_locked": false,
                    "version": "1.0.0"
                }))
            }
        }
    }

    pub fn dispatch_turn<F>(&self, prompt: &str, companion_id: Option<&str>, on_delta: F) -> Result<String, String>
    where
        F: FnMut(&str),
    {
        self.dispatch_turn_with_options(prompt, companion_id, None, false, on_delta)
    }

    pub fn dispatch_turn_with_options<F>(
        &self,
        prompt: &str,
        companion_id: Option<&str>,
        session_id: Option<&str>,
        ephemeral: bool,
        mut on_delta: F,
    ) -> Result<String, String>
    where
        F: FnMut(&str),
    {
        self.dispatch_turn_with_events(prompt, companion_id, session_id, ephemeral, move |ev_json| {
            if let Some(chunk_text) = ev_json.get("text").and_then(|t| t.as_str()) {
                on_delta(chunk_text);
            }
        })
    }

    pub fn dispatch_turn_with_events<F>(
        &self,
        prompt: &str,
        companion_id: Option<&str>,
        session_id: Option<&str>,
        ephemeral: bool,
        on_event: F,
    ) -> Result<String, String>
    where
        F: FnMut(&serde_json::Value),
    {
        self.dispatch_turn_with_events_and_role(prompt, companion_id, None, session_id, ephemeral, on_event)
    }

    pub fn dispatch_turn_with_events_and_role<F>(
        &self,
        prompt: &str,
        companion_id: Option<&str>,
        role_id: Option<&str>,
        session_id: Option<&str>,
        ephemeral: bool,
        on_event: F,
    ) -> Result<String, String>
    where
        F: FnMut(&serde_json::Value),
    {
        self.dispatch_turn_with_events_full(
            prompt,
            companion_id,
            role_id,
            session_id,
            ephemeral,
            None,
            on_event,
        )
    }

    pub fn dispatch_turn_with_events_full<F>(
        &self,
        prompt: &str,
        companion_id: Option<&str>,
        role_id: Option<&str>,
        session_id: Option<&str>,
        ephemeral: bool,
        image_data_url: Option<&str>,
        on_event: F,
    ) -> Result<String, String>
    where
        F: FnMut(&serde_json::Value),
    {
        self.dispatch_turn_with_context(
            prompt,
            companion_id,
            role_id,
            session_id,
            ephemeral,
            image_data_url,
            None,
            None,
            on_event,
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn dispatch_turn_with_context<F>(
        &self,
        prompt: &str,
        companion_id: Option<&str>,
        role_id: Option<&str>,
        session_id: Option<&str>,
        ephemeral: bool,
        image_data_url: Option<&str>,
        chat_mode: Option<&str>,
        workspace_root: Option<&str>,
        mut on_event: F,
    ) -> Result<String, String>
    where
        F: FnMut(&serde_json::Value),
    {
        self.connect(Duration::from_secs(3))?;

        let req_id = self.req_counter.fetch_add(1, Ordering::SeqCst);
        let mut params = serde_json::json!({
            "prompt": prompt,
            "session_id": session_id.unwrap_or("desktop-client"),
            "companion_id": companion_id.unwrap_or("satura"),
            "ephemeral": ephemeral,
        });
        if let Some(r) = role_id {
            if let Some(obj) = params.as_object_mut() {
                obj.insert("role_id".to_string(), serde_json::json!(r));
            }
        }
        if let Some(img) = image_data_url {
            if let Some(obj) = params.as_object_mut() {
                obj.insert("image_data_url".to_string(), serde_json::json!(img));
            }
        }
        if let Some(cm) = chat_mode {
            if let Some(obj) = params.as_object_mut() {
                obj.insert("chat_mode".to_string(), serde_json::json!(cm));
            }
        }
        if let Some(ws) = workspace_root {
            if let Some(obj) = params.as_object_mut() {
                obj.insert("workspace_root".to_string(), serde_json::json!(ws));
            }
        }
        let rpc_req = serde_json::json!({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "caelus.dispatch_turn",
            "params": params,
        });

        let payload_bytes = serde_json::to_vec(&rpc_req)
            .map_err(|e| format!("Serialization error: {}", e))?;

        let req_frame = Frame::new(FrameType::Request, req_id, payload_bytes)?;
        let serialized = req_frame.serialize();

        let (tx, rx) = mpsc::channel();
        {
            let mut map = self.pending_rpc.lock().unwrap();
            map.insert(req_id, tx);
        }

        let write_res = {
            let tp = self
                .conn_state
                .lock()
                .unwrap()
                .transport
                .clone()
                .ok_or_else(|| "Not connected".to_string())?;
            tp.write_all(&serialized).map_err(|e| {
                self.disconnect();
                format!("Failed to write to named pipe: {}", e)
            })
        };

        if let Err(e) = write_res {
            self.pending_rpc.lock().unwrap().remove(&req_id);
            return Err(e);
        }

        let mut full_text = String::new();

        let target_sid = session_id.unwrap_or("desktop-client");
        loop {
            let frame = match rx.recv_timeout(Duration::from_secs(300)) {
                Ok(f) => f,
                Err(e) => {
                    self.pending_rpc.lock().unwrap().remove(&req_id);
                    if matches!(e, mpsc::RecvTimeoutError::Timeout) {
                        let _ = self.cancel_turn(target_sid);
                    }
                    return Err(format!("Stream read timeout/closed: {}", e));
                }
            };

            match frame.frame_type {
                FrameType::Heartbeat => continue,
                FrameType::StreamDelta => {
                    if let Ok(delta_json) = serde_json::from_slice::<serde_json::Value>(&frame.payload) {
                        if delta_json.get("event").and_then(|v| v.as_str()) == Some("reset") {
                            full_text.clear();
                        }
                        if let Some(chunk_text) = delta_json.get("text").and_then(|t| t.as_str()) {
                            full_text.push_str(chunk_text);
                        }
                        on_event(&delta_json);
                    }
                }
                FrameType::StreamEnd => {
                    break;
                }
                FrameType::Error => {
                    self.pending_rpc.lock().unwrap().remove(&req_id);
                    return Err(Self::format_error_payload("Stream Error", &frame.payload));
                }
                FrameType::Response => {
                    if let Ok(err_json) = serde_json::from_slice::<serde_json::Value>(&frame.payload) {
                        if let Some(err) = err_json.get("error") {
                            self.pending_rpc.lock().unwrap().remove(&req_id);
                            return Err(format!("Stream Error: {}", err));
                        }
                    }
                    break;
                }
                _ => {}
            }
        }

        self.pending_rpc.lock().unwrap().remove(&req_id);
        Ok(full_text)
    }

    pub fn send_frame(&self, frame: Frame) -> Result<(), String> {
        self.connect(Duration::from_secs(2))?;
        let serialized = frame.serialize();
        let tp = self
            .conn_state
            .lock()
            .unwrap()
            .transport
            .clone()
            .ok_or_else(|| "Not connected".to_string())?;
        tp.write_all(&serialized).map_err(|e| {
            self.disconnect();
            format!("Failed to write frame: {}", e)
        })
    }

    pub fn send_approval_response(
        &self,
        approval_id: &str,
        decision: &str,
        double_confirmed: bool,
    ) -> Result<(), String> {
        let payload = serde_json::to_vec(&serde_json::json!({
            "approval_id": approval_id,
            "decision": decision,
            "double_confirmed": double_confirmed,
        }))
        .map_err(|e| format!("Serialization error: {}", e))?;
        let frame = Frame::new(FrameType::ApprovalResponse, 0, payload)?;
        self.send_frame(frame)
    }

    pub fn cancel_turn(&self, session_id: &str) -> Result<(), String> {
        let payload = serde_json::to_vec(&serde_json::json!({
            "session_id": session_id,
        }))
        .map_err(|e| format!("Serialization error: {}", e))?;
        let frame = Frame::new(FrameType::CancelTurn, 0, payload)?;
        self.send_frame(frame)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_frame_header_serialization_and_parsing() {
        let payload = b"Hello, Caelus IPC!".to_vec();
        let frame = Frame::new(FrameType::Request, 42, payload.clone()).unwrap();
        let bytes = frame.serialize();

        assert_eq!(bytes.len(), HEADER_SIZE + payload.len());
        assert_eq!(&bytes[0..4], &MAGIC);

        let (version, ftype, req_id, p_len) = Frame::parse_header(&bytes[0..HEADER_SIZE]).unwrap();
        assert_eq!(version, 1);
        assert_eq!(ftype, FrameType::Request);
        assert_eq!(req_id, 42);
        assert_eq!(p_len, payload.len() as u32);
    }

    #[test]
    fn test_invalid_magic_rejected() {
        let mut bad_header = [0u8; HEADER_SIZE];
        bad_header[0..4].copy_from_slice(b"NOPE");
        let result = Frame::parse_header(&bad_header);
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("Invalid frame magic"));
    }

    #[test]
    fn test_oversized_payload_rejected() {
        let huge_len = MAX_PAYLOAD_SIZE + 1;
        let mut header = [0u8; HEADER_SIZE];
        header[0..4].copy_from_slice(&MAGIC);
        header[4..6].copy_from_slice(&1u16.to_be_bytes());
        header[6..8].copy_from_slice(&(FrameType::Request as u16).to_be_bytes());
        header[8..12].copy_from_slice(&100u32.to_be_bytes());
        header[12..16].copy_from_slice(&(huge_len as u32).to_be_bytes());

        let result = Frame::parse_header(&header);
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("exceeds safety limit"));
    }

    #[test]
    fn test_user_sid_lookup() {
        // Confirm environment variable cannot override the authenticated process SID
        std::env::set_var("CAELUS_USER_SID", "S-1-5-fake-override");
        let sid_res = get_current_user_sid();
        std::env::remove_var("CAELUS_USER_SID");

        assert!(sid_res.is_ok(), "Native Win32 SID resolution failed: {:?}", sid_res.err());
        let sid = sid_res.unwrap();
        assert_ne!(sid, "S-1-5-fake-override", "Environment variable must not override token identity");
        assert!(!sid.is_empty());
        assert!(sid.starts_with("S-1-5-"), "SID format must be NT authority: {}", sid);
        println!("Resolved native Windows user SID: {}", sid);
    }

    #[test]
    fn test_live_named_pipe_roundtrip_if_configured() {
        if let Ok(pipe_name) = std::env::var("TEST_CAELUS_PIPE") {
            let client = CaelusIpcClient::new(Some(pipe_name));
            let health = client.health_check();
            assert!(health.is_ok(), "Health check failed: {:?}", health.err());
            let val = health.unwrap();
            assert_eq!(val.get("status").and_then(|s| s.as_str()), Some("running"));
        }
    }

    #[test]
    fn test_probe_pipe_exists_nonexistent() {
        let fake_pipe = r"\\.\pipe\caelus-ipc-test-nonexistent-probe-test";
        let client = CaelusIpcClient::new(Some(fake_pipe.to_string()));
        let t0 = Instant::now();
        let exists = client.probe_pipe_exists();
        let elapsed = t0.elapsed();
        assert!(!exists, "Nonexistent pipe must report false");
        assert!(elapsed < Duration::from_millis(50), "Probe must complete in <50ms (took {:?})", elapsed);
    }

    #[test]
    fn test_offline_health_check_nonblocking() {
        let fake_pipe = r"\\.\pipe\caelus-ipc-test-offline-nonblocking";
        let client = CaelusIpcClient::new(Some(fake_pipe.to_string()));
        let t0 = Instant::now();
        let res = client.health_check();
        let elapsed = t0.elapsed();

        assert!(res.is_ok(), "Offline health check must return Ok: {:?}", res.err());
        let val = res.unwrap();
        assert_eq!(val.get("status").and_then(|s| s.as_str()), Some("quiescent"));
        assert_eq!(val.get("gateway_policy").and_then(|s| s.as_str()), Some("local_only"));
        assert!(elapsed < Duration::from_millis(100), "Offline health check took {:?}, expected <100ms", elapsed);
    }

    #[test]
    fn test_concurrent_commands_no_mutex_contention() {
        use std::sync::Arc;
        let fake_pipe = r"\\.\pipe\caelus-ipc-test-concurrent-threads";
        let client = Arc::new(CaelusIpcClient::new(Some(fake_pipe.to_string())));

        let mut handles = Vec::new();
        let t0 = Instant::now();

        for _ in 0..8 {
            let c = Arc::clone(&client);
            handles.push(std::thread::spawn(move || {
                let h = c.health_check();
                assert!(h.is_ok());
                let val = h.unwrap();
                assert_eq!(val.get("status").and_then(|s| s.as_str()), Some("quiescent"));
            }));
        }

        for h in handles {
            h.join().unwrap();
        }
        let elapsed = t0.elapsed();
        assert!(elapsed < Duration::from_millis(250), "Concurrent 8 threads took {:?}, expected <250ms", elapsed);
    }

    #[test]
    fn test_duplex_frame_types_roundtrip() {
        for (ftype, json_str) in [
            (FrameType::EventPush, r#"{"event":"shadow_rules","data":{"count":1}}"#),
            (FrameType::ApprovalRequest, r#"{"approval_id":"a1","tool_name":"edit_file"}"#),
            (FrameType::ApprovalResponse, r#"{"approval_id":"a1","decision":"allow_once"}"#),
            (FrameType::CancelTurn, r#"{"session_id":"desktop-client"}"#),
        ] {
            let frame = Frame::new(ftype, 7, json_str.as_bytes().to_vec()).unwrap();
            let raw = frame.serialize();
            let mut cursor = std::io::Cursor::new(raw);
            let parsed = Frame::read_from(&mut cursor).unwrap();
            assert_eq!(parsed.frame_type, ftype);
            assert_eq!(parsed.request_id, 7);
            assert_eq!(parsed.payload, json_str.as_bytes());
        }
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn test_overlapped_pipe_concurrent_read_write_no_deadlock() {
        use std::ffi::{c_void, OsStr};
        use std::os::windows::ffi::OsStrExt;
        use std::ptr;

        const PIPE_ACCESS_DUPLEX: u32 = 0x0000_0003;
        const PIPE_TYPE_BYTE: u32 = 0x0000_0000;
        const PIPE_READMODE_BYTE: u32 = 0x0000_0000;
        const PIPE_WAIT: u32 = 0x0000_0000;

        #[link(name = "kernel32")]
        extern "system" {
            fn CreateNamedPipeW(
                lpName: *const u16,
                dwOpenMode: u32,
                dwPipeMode: u32,
                nMaxInstances: u32,
                nOutBufferSize: u32,
                nInBufferSize: u32,
                nDefaultTimeOut: u32,
                lpSecurityAttributes: *mut c_void,
            ) -> *mut c_void;
            fn ConnectNamedPipe(hNamedPipe: *mut c_void, lpOverlapped: *mut c_void) -> i32;
            fn DisconnectNamedPipe(hNamedPipe: *mut c_void) -> i32;
        }

        let pipe_name = format!(
            r"\\.\pipe\caelus-ipc-overlapped-test-{}",
            std::process::id()
        );
        let wide: Vec<u16> = OsStr::new(&pipe_name)
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();

        let server_handle = unsafe {
            CreateNamedPipeW(
                wide.as_ptr(),
                PIPE_ACCESS_DUPLEX,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                1,
                4096,
                4096,
                0,
                ptr::null_mut(),
            )
        };
        assert_ne!(server_handle, win32_pipe::INVALID_HANDLE_VALUE);
        let srv_addr = server_handle as usize;

        let server_thread = std::thread::spawn(move || unsafe {
            let h = srv_addr as *mut c_void;
            ConnectNamedPipe(h, ptr::null_mut());
            // Read client frame while reader on client is blocked waiting for server response
            let mut hdr = [0u8; HEADER_SIZE];
            let mut n: u32 = 0;
            let ok = win32_pipe::ReadFile(
                h,
                hdr.as_mut_ptr() as *mut c_void,
                HEADER_SIZE as u32,
                &mut n,
                ptr::null_mut(),
            );
            assert_ne!(ok, 0);
            let (_v, _ft, req_id, p_len) = Frame::parse_header(&hdr).unwrap();
            let mut body = vec![0u8; p_len as usize];
            if p_len > 0 {
                let ok2 = win32_pipe::ReadFile(
                    h,
                    body.as_mut_ptr() as *mut c_void,
                    p_len,
                    &mut n,
                    ptr::null_mut(),
                );
                assert_ne!(ok2, 0);
            }
            let resp = Frame::new(
                FrameType::Response,
                req_id,
                br#"{"jsonrpc":"2.0","id":1,"result":{"status":"running"}}"#.to_vec(),
            )
            .unwrap()
            .serialize();
            let ok_w = win32_pipe::WriteFile(
                h,
                resp.as_ptr() as *const c_void,
                resp.len() as u32,
                &mut n,
                ptr::null_mut(),
            );
            assert_ne!(ok_w, 0);
            std::thread::sleep(Duration::from_millis(20));
            DisconnectNamedPipe(h);
            win32_pipe::CloseHandle(h);
        });

        let client = CaelusIpcClient::new(Some(pipe_name));
        let res = client.call_rpc_with_timeout(
            "caelus.health_check",
            serde_json::json!({}),
            Duration::from_secs(2),
        );
        assert!(res.is_ok(), "Overlapped loopback RPC failed: {:?}", res.err());
        assert_eq!(res.unwrap().get("status").and_then(|s| s.as_str()), Some("running"));

        // Verify clean disconnect() while reader thread was active doesn't hang
        let t0 = Instant::now();
        client.disconnect();
        assert!(t0.elapsed() < Duration::from_secs(1));
        server_thread.join().unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn test_call_rpc_handles_error_frame_immediately() {
        use std::ffi::c_void;
        use std::ffi::OsStr;
        use std::os::windows::ffi::OsStrExt;
        use std::ptr;

        const PIPE_ACCESS_DUPLEX: u32 = 0x00000003;
        const PIPE_TYPE_BYTE: u32 = 0x00000000;
        const PIPE_READMODE_BYTE: u32 = 0x00000000;
        const PIPE_WAIT: u32 = 0x00000000;

        #[link(name = "kernel32")]
        extern "system" {
            fn CreateNamedPipeW(
                lpName: *const u16,
                dwOpenMode: u32,
                dwPipeMode: u32,
                nMaxInstances: u32,
                nOutBufferSize: u32,
                nInBufferSize: u32,
                nDefaultTimeOut: u32,
                lpSecurityAttributes: *mut c_void,
            ) -> *mut c_void;
            fn ConnectNamedPipe(hNamedPipe: *mut c_void, lpOverlapped: *mut c_void) -> i32;
            fn DisconnectNamedPipe(hNamedPipe: *mut c_void) -> i32;
        }

        let pipe_name = format!(
            r"\\.\pipe\caelus-ipc-errframe-test-{}",
            std::process::id()
        );
        let wide: Vec<u16> = OsStr::new(&pipe_name)
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();

        let server_handle = unsafe {
            CreateNamedPipeW(
                wide.as_ptr(),
                PIPE_ACCESS_DUPLEX,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                1,
                4096,
                4096,
                0,
                ptr::null_mut(),
            )
        };
        assert_ne!(server_handle, win32_pipe::INVALID_HANDLE_VALUE);
        let srv_addr = server_handle as usize;

        let server_thread = std::thread::spawn(move || unsafe {
            let h = srv_addr as *mut c_void;
            ConnectNamedPipe(h, ptr::null_mut());
            let mut hdr = [0u8; HEADER_SIZE];
            let mut n: u32 = 0;
            let ok = win32_pipe::ReadFile(
                h,
                hdr.as_mut_ptr() as *mut c_void,
                HEADER_SIZE as u32,
                &mut n,
                ptr::null_mut(),
            );
            assert_ne!(ok, 0);
            let (_v, _ft, req_id, p_len) = Frame::parse_header(&hdr).unwrap();
            let mut body = vec![0u8; p_len as usize];
            if p_len > 0 {
                let ok2 = win32_pipe::ReadFile(
                    h,
                    body.as_mut_ptr() as *mut c_void,
                    p_len,
                    &mut n,
                    ptr::null_mut(),
                );
                assert_ne!(ok2, 0);
            }
            let err_frame = Frame::new(
                FrameType::Error,
                req_id,
                br#"{"error":"daemon_busy","message":"handler failed"}"#.to_vec(),
            )
            .unwrap()
            .serialize();
            let ok_w = win32_pipe::WriteFile(
                h,
                err_frame.as_ptr() as *const c_void,
                err_frame.len() as u32,
                &mut n,
                ptr::null_mut(),
            );
            assert_ne!(ok_w, 0);
            std::thread::sleep(Duration::from_millis(20));
            DisconnectNamedPipe(h);
            win32_pipe::CloseHandle(h);
        });

        let client = CaelusIpcClient::new(Some(pipe_name));
        let t0 = Instant::now();
        let res = client.call_rpc_with_timeouts(
            "caelus.test_err",
            serde_json::json!({}),
            Duration::from_secs(2),
            Duration::from_secs(10),
        );
        let elapsed = t0.elapsed();
        assert!(res.is_err());
        let err_msg = res.unwrap_err();
        assert!(err_msg.contains("handler failed"), "Unexpected error: {}", err_msg);
        assert!(elapsed < Duration::from_secs(2), "Took too long: {:?}", elapsed);

        client.disconnect();
        server_thread.join().unwrap();
    }
}
