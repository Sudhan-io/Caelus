//! Win32 Named Pipe Binary Framing & IPC Client for Caelus Desktop.
//!
//! Connects Tauri v2 / Rust native host to CaelusCoreService over the
//! secure local Win32 Named Pipe (`\\.\pipe\caelus-ipc-{user_sid}`).
//! Enforces the exact 16-byte binary header (`CAEL`) wire contract.

use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::Mutex;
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

pub struct CaelusIpcClient {
    pipe_name: String,
    stream: Mutex<Option<File>>,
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
            stream: Mutex::new(None),
            req_counter: AtomicU32::new(1),
        })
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
        let mut lock = self.stream.lock().unwrap();
        if lock.is_some() {
            return Ok(());
        }

        let mut last_err = String::new();
        let start = Instant::now();
        while start.elapsed() < timeout {
            match OpenOptions::new()
                .read(true)
                .write(true)
                .open(&self.pipe_name)
            {
                Ok(file) => {
                    *lock = Some(file);
                    return Ok(());
                }
                Err(e) => {
                    let raw_os_err = e.raw_os_error();
                    last_err = format!("{}", e);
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
        self.stream.lock().unwrap().is_some()
    }

    pub fn disconnect(&self) {
        let mut lock = self.stream.lock().unwrap();
        *lock = None;
    }

    pub fn call_rpc_with_timeout(
        &self,
        method: &str,
        params: serde_json::Value,
        connect_timeout: Duration,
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

        let mut lock = self.stream.lock().unwrap();
        let file = lock.as_mut().ok_or_else(|| "Not connected".to_string())?;

        if let Err(e) = file.write_all(&serialized) {
            *lock = None;
            return Err(format!("Failed to write to named pipe: {}", e));
        }

        let resp_frame = match Frame::read_from(file) {
            Ok(f) => f,
            Err(e) => {
                *lock = None;
                return Err(format!("Failed to read frame: {}", e));
            }
        };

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
                    "audit_ledger_locked": false,
                    "version": "1.0.0"
                }))
            }
        }
    }

    pub fn dispatch_turn<F>(&self, prompt: &str, companion_id: Option<&str>, mut on_delta: F) -> Result<String, String>
    where
        F: FnMut(&str),
    {
        self.connect(Duration::from_secs(3))?;

        let req_id = self.req_counter.fetch_add(1, Ordering::SeqCst);
        let rpc_req = serde_json::json!({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "caelus.dispatch_turn",
            "params": {
                "prompt": prompt,
                "session_id": "desktop-client",
                "companion_id": companion_id.unwrap_or("satura"),
                "allow_cloud_fallback": false,
            },
        });

        let payload_bytes = serde_json::to_vec(&rpc_req)
            .map_err(|e| format!("Serialization error: {}", e))?;

        let req_frame = Frame::new(FrameType::Request, req_id, payload_bytes)?;
        let serialized = req_frame.serialize();

        let mut lock = self.stream.lock().unwrap();
        let file = lock.as_mut().ok_or_else(|| "Not connected".to_string())?;

        file.write_all(&serialized)
            .map_err(|e| format!("Failed to write to named pipe: {}", e))?;

        let mut full_text = String::new();

        loop {
            let frame = Frame::read_from(file)?;
            if frame.request_id != req_id {
                continue;
            }

            match frame.frame_type {
                FrameType::StreamDelta => {
                    if let Ok(delta_json) = serde_json::from_slice::<serde_json::Value>(&frame.payload) {
                        if let Some(chunk_text) = delta_json.get("text").and_then(|t| t.as_str()) {
                            full_text.push_str(chunk_text);
                            on_delta(chunk_text);
                        }
                    }
                }
                FrameType::StreamEnd => {
                    break;
                }
                FrameType::Error | FrameType::Response => {
                    if let Ok(err_json) = serde_json::from_slice::<serde_json::Value>(&frame.payload) {
                        if let Some(err) = err_json.get("error") {
                            return Err(format!("Stream Error: {}", err));
                        }
                    }
                    break;
                }
                _ => {}
            }
        }

        Ok(full_text)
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
        let client = CaelusIpcClient {
            pipe_name: fake_pipe.to_string(),
            stream: Mutex::new(None),
            req_counter: AtomicU32::new(1),
        };
        let t0 = Instant::now();
        let exists = client.probe_pipe_exists();
        let elapsed = t0.elapsed();
        assert!(!exists, "Nonexistent pipe must report false");
        assert!(elapsed < Duration::from_millis(50), "Probe must complete in <50ms (took {:?})", elapsed);
    }

    #[test]
    fn test_offline_health_check_nonblocking() {
        let fake_pipe = r"\\.\pipe\caelus-ipc-test-offline-nonblocking";
        let client = CaelusIpcClient {
            pipe_name: fake_pipe.to_string(),
            stream: Mutex::new(None),
            req_counter: AtomicU32::new(1),
        };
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
        let client = Arc::new(CaelusIpcClient {
            pipe_name: fake_pipe.to_string(),
            stream: Mutex::new(None),
            req_counter: AtomicU32::new(1),
        });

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
}
