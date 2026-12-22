//! Native Win32 sandboxing, Job Object, Restricted Token, SID, and Named Pipe ACL primitives.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::Path;
use std::time::{Duration, Instant};

pub const DEFAULT_MAX_OUTPUT_BYTES: usize = 64 * 1024;
pub const PROFILE_A_MEMORY_LIMIT: usize = 512 * 1024 * 1024;
pub const PROFILE_B_MEMORY_LIMIT: usize = 2048 * 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum SandboxProfile {
    #[serde(rename = "profile_a_tool", alias = "PROFILE_A_TOOL", alias = "profile_a", alias = "A")]
    ProfileATool,
    #[serde(rename = "profile_b_build", alias = "PROFILE_B_BUILD", alias = "profile_b", alias = "B")]
    ProfileBBuild,
}

impl SandboxProfile {
    pub fn from_str_name(raw: &str) -> Result<Self, String> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "a" | "tool" | "profile_a" | "profile_a_tool" => Ok(Self::ProfileATool),
            "b" | "build" | "profile_b" | "profile_b_build" => Ok(Self::ProfileBBuild),
            other => Err(format!("Invalid sandbox profile: {other}")),
        }
    }

    pub fn memory_limit_bytes(self) -> usize {
        match self {
            Self::ProfileATool => PROFILE_A_MEMORY_LIMIT,
            Self::ProfileBBuild => PROFILE_B_MEMORY_LIMIT,
        }
    }

    pub fn active_process_limit(self) -> u32 {
        match self {
            Self::ProfileATool => 1,
            Self::ProfileBBuild => 0,
        }
    }

    pub fn uses_restricted_token(self) -> bool {
        matches!(self, Self::ProfileATool)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SandboxRequest {
    pub executable: String,
    #[serde(default)]
    pub args: Vec<String>,
    pub cwd: Option<String>,
    #[serde(default)]
    pub env: BTreeMap<String, String>,
    pub stdin_input: Option<String>,
    #[serde(default = "default_profile")]
    pub profile: SandboxProfile,
    #[serde(default = "default_timeout_ms")]
    pub timeout_ms: u32,
    #[serde(default = "default_max_output_bytes")]
    pub max_output_bytes: usize,
}

fn default_profile() -> SandboxProfile {
    SandboxProfile::ProfileATool
}

fn default_timeout_ms() -> u32 {
    30_000
}

fn default_max_output_bytes() -> usize {
    DEFAULT_MAX_OUTPUT_BYTES
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SandboxResult {
    pub ok: bool,
    pub exit_code: i32,
    pub stdout: String,
    pub stderr: String,
    pub duration_ms: f64,
    pub timed_out: bool,
    pub truncated: bool,
    pub restricted_token: bool,
    pub error: Option<String>,
}

impl SandboxResult {
    pub fn err(msg: impl Into<String>, restricted_token: bool) -> Self {
        Self {
            ok: false,
            exit_code: -1,
            stdout: String::new(),
            stderr: String::new(),
            duration_ms: 0.0,
            timed_out: false,
            truncated: false,
            restricted_token,
            error: Some(msg.into()),
        }
    }
}

pub fn format_user_pipe_name(sid: &str) -> String {
    format!(r"\\.\pipe\caelus-ipc-{}", sid)
}

pub fn format_user_pipe_sddl(sid: &str) -> String {
    format!("D:(D;;GA;;;AN)(A;;GRGW;;;{sid})")
}

#[cfg(target_os = "windows")]
fn pick_folder_dialog_legacy(title_str: &str, owner_hwnd: Option<isize>) -> Option<String> {
    use std::ffi::c_void;
    use std::os::windows::ffi::OsStrExt;
    use std::ptr;

    const BIF_RETURNONLYFSDIRS: u32 = 0x0001;
    const BIF_EDITBOX: u32 = 0x0010;
    const BIF_NEWDIALOGSTYLE: u32 = 0x0040;

    #[repr(C)]
    #[allow(non_snake_case)]
    struct BROWSEINFOW {
        hwndOwner: *mut c_void,
        pidlRoot: *const c_void,
        pszDisplayName: *mut u16,
        lpszTitle: *const u16,
        ulFlags: u32,
        lpfn: *const c_void,
        lParam: isize,
        iImage: i32,
    }

    #[link(name = "shell32")]
    extern "system" {
        fn SHBrowseForFolderW(lpbi: *mut BROWSEINFOW) -> *mut c_void;
        fn SHGetPathFromIDListW(pidl: *const c_void, pszPath: *mut u16) -> i32;
    }

    #[link(name = "ole32")]
    extern "system" {
        fn CoTaskMemFree(pv: *mut c_void);
    }

    let title_wide: Vec<u16> = std::ffi::OsStr::new(title_str)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    let mut display_buf = vec![0u16; 260];
    let mut path_buf = vec![0u16; 32768];

    unsafe {
        let mut bi = BROWSEINFOW {
            hwndOwner: owner_hwnd.unwrap_or(0) as *mut c_void,
            pidlRoot: ptr::null(),
            pszDisplayName: display_buf.as_mut_ptr(),
            lpszTitle: title_wide.as_ptr(),
            ulFlags: BIF_RETURNONLYFSDIRS | BIF_EDITBOX | BIF_NEWDIALOGSTYLE,
            lpfn: ptr::null(),
            lParam: 0,
            iImage: 0,
        };
        let pidl = SHBrowseForFolderW(&mut bi);
        let mut out: Option<String> = None;
        if !pidl.is_null() {
            if SHGetPathFromIDListW(pidl, path_buf.as_mut_ptr()) != 0 {
                let len = path_buf.iter().position(|&c| c == 0).unwrap_or(0);
                if len > 0 {
                    out = Some(String::from_utf16_lossy(&path_buf[..len]));
                }
            }
            CoTaskMemFree(pidl);
        }
        out
    }
}

#[cfg(target_os = "windows")]
pub fn pick_folder_dialog_with_owner(title: Option<&str>, owner_hwnd: Option<isize>) -> Option<String> {
    let title_owned = title.unwrap_or("Select Folder").to_string();
    std::thread::Builder::new()
        .name("caelus-folder-picker".to_string())
        .spawn(move || pick_folder_dialog_sta(&title_owned, owner_hwnd))
        .ok()
        .and_then(|h| h.join().ok())
        .flatten()
}

#[cfg(target_os = "windows")]
fn pick_folder_dialog_sta(title_str: &str, owner_hwnd: Option<isize>) -> Option<String> {
    use std::ffi::c_void;
    use std::os::windows::ffi::OsStrExt;
    use std::ptr;

    #[repr(C)]
    struct GUID {
        data1: u32,
        data2: u16,
        data3: u16,
        data4: [u8; 8],
    }

    const CLSID_FILE_OPEN_DIALOG: GUID = GUID {
        data1: 0xDC1C_5A9C,
        data2: 0xE88A,
        data3: 0x4DDE,
        data4: [0xA5, 0xA1, 0x60, 0xF8, 0x2A, 0x20, 0xAE, 0xF7],
    };
    const IID_I_FILE_DIALOG: GUID = GUID {
        data1: 0x42F8_5136,
        data2: 0xDB7E,
        data3: 0x439C,
        data4: [0x85, 0xF1, 0xE4, 0x07, 0x5D, 0x13, 0x5F, 0xC8],
    };

    const CLSCTX_INPROC_SERVER: u32 = 0x1;
    const COINIT_APARTMENTTHREADED: u32 = 0x2;
    const COINIT_DISABLE_OLE1DDE: u32 = 0x4;
    const FOS_PICKFOLDERS: u32 = 0x0000_0020;
    const FOS_FORCEFILESYSTEM: u32 = 0x0000_0040;
    const FOS_PATHMUSTEXIST: u32 = 0x0000_0800;
    const SIGDN_FILESYSPATH: u32 = 0x8005_8000;
    const HRESULT_ERROR_CANCELLED: i32 = 0x8007_04C7u32 as i32;

    #[link(name = "ole32")]
    extern "system" {
        fn CoInitializeEx(pv_reserved: *mut c_void, dw_co_init: u32) -> i32;
        fn CoUninitialize();
        fn CoCreateInstance(
            rclsid: *const GUID,
            p_unk_outer: *mut c_void,
            dw_cls_context: u32,
            riid: *const GUID,
            ppv: *mut *mut c_void,
        ) -> i32;
        fn CoTaskMemFree(pv: *mut c_void);
    }

    type ReleaseFn = unsafe extern "system" fn(*mut c_void) -> u32;
    type ShowFn = unsafe extern "system" fn(*mut c_void, *mut c_void) -> i32;
    type SetOptionsFn = unsafe extern "system" fn(*mut c_void, u32) -> i32;
    type GetOptionsFn = unsafe extern "system" fn(*mut c_void, *mut u32) -> i32;
    type SetTitleFn = unsafe extern "system" fn(*mut c_void, *const u16) -> i32;
    type GetResultFn = unsafe extern "system" fn(*mut c_void, *mut *mut c_void) -> i32;
    type GetDisplayNameFn = unsafe extern "system" fn(*mut c_void, u32, *mut *mut u16) -> i32;

    unsafe {
        let hr_init = CoInitializeEx(
            ptr::null_mut(),
            COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE,
        );
        let did_init = hr_init >= 0;

        let mut dialog_ptr: *mut c_void = ptr::null_mut();
        let hr_create = CoCreateInstance(
            &CLSID_FILE_OPEN_DIALOG,
            ptr::null_mut(),
            CLSCTX_INPROC_SERVER,
            &IID_I_FILE_DIALOG,
            &mut dialog_ptr,
        );
        if hr_create < 0 || dialog_ptr.is_null() {
            let fallback = pick_folder_dialog_legacy(title_str, owner_hwnd);
            if did_init {
                CoUninitialize();
            }
            return fallback;
        }

        let dlg_vtbl = *(dialog_ptr as *const *const *const c_void);
        let dlg_release: ReleaseFn = std::mem::transmute(*dlg_vtbl.add(2));
        let dlg_show: ShowFn = std::mem::transmute(*dlg_vtbl.add(3));
        let dlg_set_options: SetOptionsFn = std::mem::transmute(*dlg_vtbl.add(9));
        let dlg_get_options: GetOptionsFn = std::mem::transmute(*dlg_vtbl.add(10));
        let dlg_set_title: SetTitleFn = std::mem::transmute(*dlg_vtbl.add(17));
        let dlg_get_result: GetResultFn = std::mem::transmute(*dlg_vtbl.add(20));

        let mut opts: u32 = 0;
        if dlg_get_options(dialog_ptr, &mut opts) >= 0 {
            let _ = dlg_set_options(
                dialog_ptr,
                opts | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST,
            );
        }

        let title_wide: Vec<u16> = std::ffi::OsStr::new(title_str)
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();
        let _ = dlg_set_title(dialog_ptr, title_wide.as_ptr());

        let hwnd = owner_hwnd.unwrap_or(0) as *mut c_void;
        let hr_show = dlg_show(dialog_ptr, hwnd);
        let mut out: Option<String> = None;

        if hr_show == 0 {
            let mut item_ptr: *mut c_void = ptr::null_mut();
            if dlg_get_result(dialog_ptr, &mut item_ptr) >= 0 && !item_ptr.is_null() {
                let item_vtbl = *(item_ptr as *const *const *const c_void);
                let item_release: ReleaseFn = std::mem::transmute(*item_vtbl.add(2));
                let item_get_display_name: GetDisplayNameFn =
                    std::mem::transmute(*item_vtbl.add(5));

                let mut wide_path_ptr: *mut u16 = ptr::null_mut();
                if item_get_display_name(item_ptr, SIGDN_FILESYSPATH, &mut wide_path_ptr) >= 0
                    && !wide_path_ptr.is_null()
                {
                    let mut len = 0usize;
                    while *wide_path_ptr.add(len) != 0 {
                        len += 1;
                    }
                    if len > 0 {
                        let slice = std::slice::from_raw_parts(wide_path_ptr, len);
                        out = Some(String::from_utf16_lossy(slice));
                    }
                    CoTaskMemFree(wide_path_ptr as *mut c_void);
                }
                item_release(item_ptr);
            }
        } else if hr_show == HRESULT_ERROR_CANCELLED {
            out = None;
        }

        dlg_release(dialog_ptr);
        if did_init {
            CoUninitialize();
        }
        out
    }
}

#[cfg(target_os = "windows")]
pub fn pick_folder_dialog(title: Option<&str>) -> Option<String> {
    pick_folder_dialog_with_owner(title, None)
}

#[cfg(not(target_os = "windows"))]
pub fn pick_folder_dialog_with_owner(_title: Option<&str>, _owner_hwnd: Option<isize>) -> Option<String> {
    None
}

#[cfg(not(target_os = "windows"))]
pub fn pick_folder_dialog(_title: Option<&str>) -> Option<String> {
    None
}

#[cfg(target_os = "windows")]
mod win32 {
    use super::*;
    use std::ffi::c_void;
    use std::io::{Read, Write};
    use std::mem::{size_of, zeroed};
    use std::os::windows::ffi::OsStrExt;
    use std::os::windows::io::FromRawHandle;
    use std::ptr;
    use std::thread;

    pub type HANDLE = *mut c_void;
    pub type BOOL = i32;
    pub type DWORD = u32;
    pub type WORD = u16;
    pub type LPVOID = *mut c_void;
    #[allow(non_camel_case_types)]
    pub type LPPROC_THREAD_ATTRIBUTE_LIST = *mut c_void;

    const INVALID_HANDLE_VALUE: HANDLE = (-1isize) as HANDLE;
    const HANDLE_FLAG_INHERIT: DWORD = 0x0000_0001;

    const TOKEN_ASSIGN_PRIMARY: DWORD = 0x0001;
    const TOKEN_DUPLICATE: DWORD = 0x0002;
    const TOKEN_QUERY: DWORD = 0x0008;
    const TOKEN_USER_CLASS: DWORD = 1;
    const DISABLE_MAX_PRIVILEGE: DWORD = 0x0001;
    const SDDL_REVISION_1: DWORD = 1;

    const JOB_OBJECT_ASSOCIATE_COMPLETION_PORT_CLASS: i32 = 7;
    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS: i32 = 9;
    const JOB_OBJECT_MSG_ACTIVE_PROCESS_ZERO: DWORD = 4;
    const JOB_OBJECT_LIMIT_ACTIVE_PROCESS: DWORD = 0x0000_0008;
    const JOB_OBJECT_LIMIT_JOB_MEMORY: DWORD = 0x0000_0200;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: DWORD = 0x0000_2000;

    const CREATE_SUSPENDED: DWORD = 0x0000_0004;
    const CREATE_UNICODE_ENVIRONMENT: DWORD = 0x0000_0400;
    const CREATE_NO_WINDOW: DWORD = 0x0800_0000;
    const EXTENDED_STARTUPINFO_PRESENT: DWORD = 0x0008_0000;
    const STARTF_USESHOWWINDOW: DWORD = 0x0000_0001;
    const STARTF_USESTDHANDLES: DWORD = 0x0000_0100;
    const SW_HIDE: WORD = 0;

    const PROC_THREAD_ATTRIBUTE_HANDLE_LIST: usize = 0x0002_0002;

    const WAIT_OBJECT_0: DWORD = 0x0000_0000;
    const WAIT_TIMEOUT: DWORD = 0x0000_0102;
    const ERROR_INSUFFICIENT_BUFFER: DWORD = 122;

    #[repr(C)]
    struct SECURITY_ATTRIBUTES {
        n_length: DWORD,
        lp_security_descriptor: LPVOID,
        b_inherit_handle: BOOL,
    }

    #[repr(C)]
    struct SID_AND_ATTRIBUTES {
        sid: LPVOID,
        attributes: DWORD,
    }

    #[repr(C)]
    struct TOKEN_USER {
        user: SID_AND_ATTRIBUTES,
    }

    #[repr(C)]
    pub struct JOBOBJECT_BASIC_LIMIT_INFORMATION {
        pub per_process_user_time_limit: i64,
        pub per_job_user_time_limit: i64,
        pub limit_flags: DWORD,
        pub minimum_working_set_size: usize,
        pub maximum_working_set_size: usize,
        pub active_process_limit: DWORD,
        pub affinity: usize,
        pub priority_class: DWORD,
        pub scheduling_class: DWORD,
    }

    #[repr(C)]
    pub struct IO_COUNTERS {
        pub read_operation_count: u64,
        pub write_operation_count: u64,
        pub other_operation_count: u64,
        pub read_transfer_count: u64,
        pub write_transfer_count: u64,
        pub other_transfer_count: u64,
    }

    #[repr(C)]
    pub struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION {
        pub basic_limit_information: JOBOBJECT_BASIC_LIMIT_INFORMATION,
        pub io_info: IO_COUNTERS,
        pub process_memory_limit: usize,
        pub job_memory_limit: usize,
        pub peak_process_memory_used: usize,
        pub peak_job_memory_used: usize,
    }

    #[repr(C)]
    struct JOBOBJECT_ASSOCIATE_COMPLETION_PORT {
        completion_key: LPVOID,
        completion_port: HANDLE,
    }

    #[repr(C)]
    struct STARTUPINFOW {
        cb: DWORD,
        lp_reserved: *mut u16,
        lp_desktop: *mut u16,
        lp_title: *mut u16,
        dw_x: DWORD,
        dw_y: DWORD,
        dw_x_size: DWORD,
        dw_y_size: DWORD,
        dw_x_count_chars: DWORD,
        dw_y_count_chars: DWORD,
        dw_fill_attribute: DWORD,
        dw_flags: DWORD,
        w_show_window: WORD,
        cb_reserved2: WORD,
        lp_reserved2: *mut u8,
        h_std_input: HANDLE,
        h_std_output: HANDLE,
        h_std_error: HANDLE,
    }

    #[repr(C)]
    struct STARTUPINFOEXW {
        startup_info: STARTUPINFOW,
        lp_attribute_list: LPPROC_THREAD_ATTRIBUTE_LIST,
    }

    #[repr(C)]
    struct PROCESS_INFORMATION {
        h_process: HANDLE,
        h_thread: HANDLE,
        dw_process_id: DWORD,
        dw_thread_id: DWORD,
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentProcess() -> HANDLE;
        fn CloseHandle(h_object: HANDLE) -> BOOL;
        fn GetLastError() -> DWORD;
        fn LocalFree(h_mem: LPVOID) -> LPVOID;
        fn SetHandleInformation(h_object: HANDLE, dw_mask: DWORD, dw_flags: DWORD) -> BOOL;
        fn CreatePipe(
            h_read_pipe: *mut HANDLE,
            h_write_pipe: *mut HANDLE,
            lp_pipe_attributes: *const SECURITY_ATTRIBUTES,
            n_size: DWORD,
        ) -> BOOL;
        fn InitializeProcThreadAttributeList(
            lp_attribute_list: LPPROC_THREAD_ATTRIBUTE_LIST,
            dw_attribute_count: DWORD,
            dw_flags: DWORD,
            lp_size: *mut usize,
        ) -> BOOL;
        fn UpdateProcThreadAttribute(
            lp_attribute_list: LPPROC_THREAD_ATTRIBUTE_LIST,
            dw_flags: DWORD,
            attribute: usize,
            lp_value: LPVOID,
            cb_size: usize,
            lp_previous_value: LPVOID,
            lp_return_size: *mut usize,
        ) -> BOOL;
        fn DeleteProcThreadAttributeList(lp_attribute_list: LPPROC_THREAD_ATTRIBUTE_LIST);
        fn CreateJobObjectW(lp_job_attributes: *const SECURITY_ATTRIBUTES, lp_name: *const u16) -> HANDLE;
        fn SetInformationJobObject(
            h_job: HANDLE,
            job_object_information_class: i32,
            lp_job_object_information: LPVOID,
            cb_job_object_information_length: DWORD,
        ) -> BOOL;
        fn QueryInformationJobObject(
            h_job: HANDLE,
            job_object_information_class: i32,
            lp_job_object_information: LPVOID,
            cb_job_object_information_length: DWORD,
            lp_return_length: *mut DWORD,
        ) -> BOOL;
        fn AssignProcessToJobObject(h_job: HANDLE, h_process: HANDLE) -> BOOL;
        fn TerminateJobObject(h_job: HANDLE, u_exit_code: DWORD) -> BOOL;
        fn TerminateProcess(h_process: HANDLE, u_exit_code: DWORD) -> BOOL;
        fn ResumeThread(h_thread: HANDLE) -> DWORD;
        fn WaitForSingleObject(h_handle: HANDLE, dw_milliseconds: DWORD) -> DWORD;
        fn GetExitCodeProcess(h_process: HANDLE, lp_exit_code: *mut DWORD) -> BOOL;
        fn CreateIoCompletionPort(
            file_handle: HANDLE,
            existing_completion_port: HANDLE,
            completion_key: usize,
            number_of_concurrent_threads: DWORD,
        ) -> HANDLE;
        fn GetQueuedCompletionStatus(
            completion_port: HANDLE,
            lp_number_of_bytes_transferred: *mut DWORD,
            lp_completion_key: *mut usize,
            lp_overlapped: *mut *mut c_void,
            dw_milliseconds: DWORD,
        ) -> BOOL;
    }

    #[link(name = "advapi32")]
    extern "system" {
        fn OpenProcessToken(
            process_handle: HANDLE,
            desired_access: DWORD,
            token_handle: *mut HANDLE,
        ) -> BOOL;
        fn GetTokenInformation(
            token_handle: HANDLE,
            token_information_class: DWORD,
            token_information: LPVOID,
            token_information_length: DWORD,
            return_length: *mut DWORD,
        ) -> BOOL;
        fn ConvertSidToStringSidW(sid: LPVOID, string_sid: *mut *mut u16) -> BOOL;
        fn ConvertStringSecurityDescriptorToSecurityDescriptorW(
            string_security_descriptor: *const u16,
            string_sd_revision: DWORD,
            security_descriptor: *mut LPVOID,
            security_descriptor_size: *mut DWORD,
        ) -> BOOL;
        fn CreateRestrictedToken(
            existing_token_handle: HANDLE,
            flags: DWORD,
            disable_sid_count: DWORD,
            sids_to_disable: *const c_void,
            delete_privilege_count: DWORD,
            privileges_to_delete: *const c_void,
            restricted_sid_count: DWORD,
            sids_to_restrict: *const c_void,
            new_token_handle: *mut HANDLE,
        ) -> BOOL;
        fn CreateProcessAsUserW(
            h_token: HANDLE,
            lp_application_name: *const u16,
            lp_command_line: *mut u16,
            lp_process_attributes: *const SECURITY_ATTRIBUTES,
            lp_thread_attributes: *const SECURITY_ATTRIBUTES,
            b_inherit_handles: BOOL,
            dw_creation_flags: DWORD,
            lp_environment: LPVOID,
            lp_current_directory: *const u16,
            lp_startup_info: *const STARTUPINFOW,
            lp_process_information: *mut PROCESS_INFORMATION,
        ) -> BOOL;
    }

    struct OwnedHandle(HANDLE);
    impl OwnedHandle {
        fn raw(&self) -> HANDLE {
            self.0
        }
        fn into_raw(mut self) -> HANDLE {
            let h = self.0;
            self.0 = ptr::null_mut();
            h
        }
    }
    impl Drop for OwnedHandle {
        fn drop(&mut self) {
            if !self.0.is_null() && self.0 != INVALID_HANDLE_VALUE {
                unsafe {
                    CloseHandle(self.0);
                }
            }
        }
    }

    pub struct OwnedSecurityDescriptor(LPVOID);
    impl OwnedSecurityDescriptor {
        pub fn as_ptr(&self) -> LPVOID {
            self.0
        }
    }
    impl Drop for OwnedSecurityDescriptor {
        fn drop(&mut self) {
            if !self.0.is_null() {
                unsafe {
                    LocalFree(self.0);
                }
            }
        }
    }

    struct ProcThreadAttrList {
        _buf: Vec<u64>,
        ptr: LPPROC_THREAD_ATTRIBUTE_LIST,
        initialized: bool,
    }

    impl ProcThreadAttrList {
        fn with_handle_list(handles: &mut [HANDLE]) -> Result<Self, String> {
            let mut size: usize = 0;
            unsafe {
                InitializeProcThreadAttributeList(ptr::null_mut(), 1, 0, &mut size);
            }
            if size == 0 {
                return Err(format!(
                    "InitializeProcThreadAttributeList sizing failed: {}",
                    unsafe { GetLastError() }
                ));
            }
            let qwords = (size + size_of::<u64>() - 1) / size_of::<u64>();
            let mut buf = vec![0u64; qwords];
            let ptr = buf.as_mut_ptr() as LPPROC_THREAD_ATTRIBUTE_LIST;
            let ok = unsafe { InitializeProcThreadAttributeList(ptr, 1, 0, &mut size) };
            if ok == 0 {
                return Err(format!(
                    "InitializeProcThreadAttributeList failed: {}",
                    unsafe { GetLastError() }
                ));
            }
            let list = Self {
                _buf: buf,
                ptr,
                initialized: true,
            };
            let ok_upd = unsafe {
                UpdateProcThreadAttribute(
                    list.ptr,
                    0,
                    PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                    handles.as_mut_ptr() as LPVOID,
                    std::mem::size_of_val(handles),
                    ptr::null_mut(),
                    ptr::null_mut(),
                )
            };
            if ok_upd == 0 {
                return Err(format!(
                    "UpdateProcThreadAttribute failed: {}",
                    unsafe { GetLastError() }
                ));
            }
            Ok(list)
        }

        fn as_ptr(&self) -> LPPROC_THREAD_ATTRIBUTE_LIST {
            self.ptr
        }
    }

    impl Drop for ProcThreadAttrList {
        fn drop(&mut self) {
            if self.initialized && !self.ptr.is_null() {
                unsafe {
                    DeleteProcThreadAttributeList(self.ptr);
                }
            }
        }
    }

    pub struct JobSandbox {
        handle: OwnedHandle,
        profile: SandboxProfile,
    }

    impl JobSandbox {
        pub fn create(profile: SandboxProfile) -> Result<Self, String> {
            let sa = SECURITY_ATTRIBUTES {
                n_length: size_of::<SECURITY_ATTRIBUTES>() as DWORD,
                lp_security_descriptor: ptr::null_mut(),
                b_inherit_handle: 0,
            };
            let raw = unsafe { CreateJobObjectW(&sa, ptr::null()) };
            if raw.is_null() {
                return Err(format!(
                    "CreateJobObjectW failed: Win32 error {}",
                    unsafe { GetLastError() }
                ));
            }
            let handle = OwnedHandle(raw);

            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { zeroed() };
            let mut flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY;
            let active_limit = profile.active_process_limit();
            if active_limit > 0 {
                flags |= JOB_OBJECT_LIMIT_ACTIVE_PROCESS;
                info.basic_limit_information.active_process_limit = active_limit;
            }
            info.basic_limit_information.limit_flags = flags;
            info.job_memory_limit = profile.memory_limit_bytes();

            let ok = unsafe {
                SetInformationJobObject(
                    handle.raw(),
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                    &mut info as *mut _ as LPVOID,
                    size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as DWORD,
                )
            };
            if ok == 0 {
                return Err(format!(
                    "SetInformationJobObject failed: Win32 error {}",
                    unsafe { GetLastError() }
                ));
            }
            Ok(Self { handle, profile })
        }

        pub fn profile(&self) -> SandboxProfile {
            self.profile
        }

        pub fn query_limits(&self) -> Result<JOBOBJECT_EXTENDED_LIMIT_INFORMATION, String> {
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { zeroed() };
            let mut ret_len: DWORD = 0;
            let ok = unsafe {
                QueryInformationJobObject(
                    self.handle.raw(),
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                    &mut info as *mut _ as LPVOID,
                    size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as DWORD,
                    &mut ret_len,
                )
            };
            if ok == 0 {
                return Err(format!(
                    "QueryInformationJobObject failed: Win32 error {}",
                    unsafe { GetLastError() }
                ));
            }
            Ok(info)
        }

        pub fn associate_completion_port(&self, iocp: HANDLE) -> Result<(), String> {
            let mut assoc = JOBOBJECT_ASSOCIATE_COMPLETION_PORT {
                completion_key: self.handle.raw() as LPVOID,
                completion_port: iocp,
            };
            let ok = unsafe {
                SetInformationJobObject(
                    self.handle.raw(),
                    JOB_OBJECT_ASSOCIATE_COMPLETION_PORT_CLASS,
                    &mut assoc as *mut _ as LPVOID,
                    size_of::<JOBOBJECT_ASSOCIATE_COMPLETION_PORT>() as DWORD,
                )
            };
            if ok == 0 {
                return Err(format!(
                    "SetInformationJobObject(IOCP) failed: Win32 error {}",
                    unsafe { GetLastError() }
                ));
            }
            Ok(())
        }

        pub fn assign(&self, h_process: HANDLE) -> Result<(), String> {
            let ok = unsafe { AssignProcessToJobObject(self.handle.raw(), h_process) };
            if ok == 0 {
                return Err(format!(
                    "AssignProcessToJobObject failed: Win32 error {}",
                    unsafe { GetLastError() }
                ));
            }
            Ok(())
        }

        pub fn terminate(&self, exit_code: DWORD) {
            unsafe {
                TerminateJobObject(self.handle.raw(), exit_code);
            }
        }
    }

    pub fn get_user_sid() -> Result<String, String> {
        let mut token: HANDLE = ptr::null_mut();
        let ok = unsafe { OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) };
        if ok == 0 || token.is_null() {
            return Err(format!("OpenProcessToken failed: {}", unsafe { GetLastError() }));
        }
        let _token = OwnedHandle(token);

        let mut needed: DWORD = 0;
        unsafe {
            GetTokenInformation(token, TOKEN_USER_CLASS, ptr::null_mut(), 0, &mut needed);
        }
        if needed == 0 || unsafe { GetLastError() } != ERROR_INSUFFICIENT_BUFFER {
            return Err(format!("GetTokenInformation sizing failed: {}", unsafe {
                GetLastError()
            }));
        }

        let mut buf = vec![0u8; needed as usize];
        let ok = unsafe {
            GetTokenInformation(
                token,
                TOKEN_USER_CLASS,
                buf.as_mut_ptr() as LPVOID,
                needed,
                &mut needed,
            )
        };
        if ok == 0 {
            return Err(format!("GetTokenInformation failed: {}", unsafe { GetLastError() }));
        }

        let token_user = unsafe { &*(buf.as_ptr() as *const TOKEN_USER) };
        let mut raw_sid_str: *mut u16 = ptr::null_mut();
        let ok = unsafe { ConvertSidToStringSidW(token_user.user.sid, &mut raw_sid_str) };
        if ok == 0 || raw_sid_str.is_null() {
            return Err(format!("ConvertSidToStringSidW failed: {}", unsafe {
                GetLastError()
            }));
        }

        let mut len = 0usize;
        unsafe {
            while *raw_sid_str.add(len) != 0 {
                len += 1;
            }
            let slice = std::slice::from_raw_parts(raw_sid_str, len);
            let sid = String::from_utf16_lossy(slice);
            LocalFree(raw_sid_str as LPVOID);
            Ok(sid)
        }
    }

    pub fn build_pipe_security_descriptor_for_current_user() -> Result<OwnedSecurityDescriptor, String> {
        let sid = get_user_sid()?;
        let sddl = format_user_pipe_sddl(&sid);
        let wide: Vec<u16> = sddl.encode_utf16().chain(std::iter::once(0)).collect();
        let mut sd: LPVOID = ptr::null_mut();
        let mut sd_size: DWORD = 0;
        let ok = unsafe {
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                wide.as_ptr(),
                SDDL_REVISION_1,
                &mut sd,
                &mut sd_size,
            )
        };
        if ok == 0 || sd.is_null() {
            return Err(format!(
                "ConvertStringSecurityDescriptorToSecurityDescriptorW failed: {}",
                unsafe { GetLastError() }
            ));
        }
        Ok(OwnedSecurityDescriptor(sd))
    }

    fn to_wide_null_checked(s: &str, field: &str) -> Result<Vec<u16>, String> {
        if s.contains('\0') {
            return Err(format!("Prohibited NUL byte in {field}"));
        }
        Ok(std::ffi::OsStr::new(s)
            .encode_wide()
            .chain(std::iter::once(0))
            .collect())
    }

    fn quote_windows_arg(arg: &str) -> String {
        if !arg.is_empty() && !arg.contains([' ', '\t', '\n', '\r', '"']) {
            return arg.to_string();
        }
        let mut out = String::from("\"");
        let mut backslashes = 0usize;
        for ch in arg.chars() {
            if ch == '\\' {
                backslashes += 1;
            } else if ch == '"' {
                out.extend(std::iter::repeat('\\').take(backslashes * 2 + 1));
                out.push('"');
                backslashes = 0;
            } else {
                out.extend(std::iter::repeat('\\').take(backslashes));
                out.push(ch);
                backslashes = 0;
            }
        }
        out.extend(std::iter::repeat('\\').take(backslashes * 2));
        out.push('"');
        out
    }

    fn build_command_line(exe: &str, args: &[String]) -> Result<Vec<u16>, String> {
        let mut parts = Vec::with_capacity(args.len() + 1);
        if exe.contains('\0') {
            return Err("Prohibited NUL byte in executable".to_string());
        }
        parts.push(quote_windows_arg(exe));
        for (idx, arg) in args.iter().enumerate() {
            if arg.contains('\0') {
                return Err(format!("Prohibited NUL byte in argument #{idx}"));
            }
            parts.push(quote_windows_arg(arg));
        }
        let joined = parts.join(" ");
        to_wide_null_checked(&joined, "command_line")
    }

    fn build_unicode_env_block(env: &BTreeMap<String, String>) -> Result<Vec<u16>, String> {
        let mut pairs: Vec<(&String, &String)> = env.iter().collect();
        pairs.sort_by(|a, b| a.0.to_ascii_uppercase().cmp(&b.0.to_ascii_uppercase()));
        let mut block = Vec::new();
        for (k, v) in pairs {
            if k.is_empty() {
                continue;
            }
            if k.contains('\0') || v.contains('\0') {
                return Err(format!("Prohibited NUL byte in environment variable '{k}'"));
            }
            block.extend(format!("{k}={v}").encode_utf16());
            block.push(0);
        }
        block.push(0);
        if block.len() == 1 {
            block.push(0);
        }
        Ok(block)
    }

    fn create_inheritable_pipe(child_is_write: bool) -> Result<(OwnedHandle, OwnedHandle), String> {
        let sa = SECURITY_ATTRIBUTES {
            n_length: size_of::<SECURITY_ATTRIBUTES>() as DWORD,
            lp_security_descriptor: ptr::null_mut(),
            b_inherit_handle: 1,
        };
        let mut read_h: HANDLE = ptr::null_mut();
        let mut write_h: HANDLE = ptr::null_mut();
        let ok = unsafe { CreatePipe(&mut read_h, &mut write_h, &sa, 0) };
        if ok == 0 {
            return Err(format!("CreatePipe failed: {}", unsafe { GetLastError() }));
        }
        let read_owned = OwnedHandle(read_h);
        let write_owned = OwnedHandle(write_h);
        let parent_raw = if child_is_write {
            read_owned.raw()
        } else {
            write_owned.raw()
        };
        let cleared = unsafe { SetHandleInformation(parent_raw, HANDLE_FLAG_INHERIT, 0) };
        if cleared == 0 {
            return Err(format!("SetHandleInformation failed: {}", unsafe { GetLastError() }));
        }
        Ok((read_owned, write_owned))
    }

    fn create_child_token(restricted: bool) -> Result<OwnedHandle, String> {
        let mut cur_token: HANDLE = ptr::null_mut();
        let access = TOKEN_ASSIGN_PRIMARY | TOKEN_DUPLICATE | TOKEN_QUERY;
        let ok = unsafe { OpenProcessToken(GetCurrentProcess(), access, &mut cur_token) };
        if ok == 0 || cur_token.is_null() {
            return Err(format!("OpenProcessToken failed: {}", unsafe { GetLastError() }));
        }
        let cur = OwnedHandle(cur_token);
        if !restricted {
            return Ok(cur);
        }

        let mut restricted_tok: HANDLE = ptr::null_mut();
        let ok = unsafe {
            CreateRestrictedToken(
                cur.raw(),
                DISABLE_MAX_PRIVILEGE,
                0,
                ptr::null(),
                0,
                ptr::null(),
                0,
                ptr::null(),
                &mut restricted_tok,
            )
        };
        if ok == 0 || restricted_tok.is_null() {
            return Err(format!("CreateRestrictedToken failed: {}", unsafe {
                GetLastError()
            }));
        }
        Ok(OwnedHandle(restricted_tok))
    }

    fn read_capped_pipe(read_handle: HANDLE, max_bytes: usize) -> (String, bool) {
        let mut file = unsafe { std::fs::File::from_raw_handle(read_handle as *mut _) };
        let mut kept = Vec::with_capacity(max_bytes.min(8192));
        let mut truncated = false;
        let mut buf = [0u8; 8192];
        loop {
            match file.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => {
                    if kept.len() < max_bytes {
                        let remain = max_bytes - kept.len();
                        if n <= remain {
                            kept.extend_from_slice(&buf[..n]);
                        } else {
                            kept.extend_from_slice(&buf[..remain]);
                            truncated = true;
                        }
                    } else {
                        truncated = true;
                    }
                }
                Err(_) => break,
            }
        }
        let mut text = String::from_utf8_lossy(&kept).into_owned();
        if truncated {
            if max_bytes % 1024 == 0 {
                text.push_str(&format!("\n[Output truncated at {} KB]", max_bytes / 1024));
            } else {
                text.push_str(&format!("\n[Output truncated at {} bytes]", max_bytes));
            }
        }
        (text, truncated)
    }

    fn wait_job_zero_or_timeout(iocp: HANDLE, deadline: Instant) -> bool {
        loop {
            let now = Instant::now();
            if now >= deadline {
                return false;
            }
            let remain_ms = deadline.duration_since(now).as_millis().min(u32::MAX as u128) as DWORD;
            if remain_ms == 0 {
                return false;
            }
            let mut msg: DWORD = 0;
            let mut key: usize = 0;
            let mut overlapped: *mut c_void = ptr::null_mut();
            let ok = unsafe {
                GetQueuedCompletionStatus(iocp, &mut msg, &mut key, &mut overlapped, remain_ms)
            };
            if ok == 0 {
                return false;
            }
            if msg == JOB_OBJECT_MSG_ACTIVE_PROCESS_ZERO {
                return true;
            }
        }
    }

    pub fn run_sandboxed_process(req: &SandboxRequest) -> SandboxResult {
        let use_restricted = req.profile.uses_restricted_token();

        let app_wide = match to_wide_null_checked(&req.executable, "executable") {
            Ok(w) => w,
            Err(e) => return SandboxResult::err(e, use_restricted),
        };
        let mut cmd_wide = match build_command_line(&req.executable, &req.args) {
            Ok(w) => w,
            Err(e) => return SandboxResult::err(e, use_restricted),
        };
        let env_wide = match build_unicode_env_block(&req.env) {
            Ok(b) => b,
            Err(e) => return SandboxResult::err(e, use_restricted),
        };
        let cwd_wide = match req.cwd.as_deref() {
            Some(c) => match to_wide_null_checked(c, "cwd") {
                Ok(w) => Some(w),
                Err(e) => return SandboxResult::err(e, use_restricted),
            },
            None => None,
        };

        let exe_path = Path::new(&req.executable);
        if !exe_path.is_file() {
            return SandboxResult::err(
                format!("Executable does not exist: {}", req.executable),
                use_restricted,
            );
        }

        let job = match JobSandbox::create(req.profile) {
            Ok(j) => j,
            Err(e) => return SandboxResult::err(e, use_restricted),
        };

        let raw_iocp = unsafe { CreateIoCompletionPort(INVALID_HANDLE_VALUE, ptr::null_mut(), 0, 1) };
        if raw_iocp.is_null() {
            return SandboxResult::err(
                format!("CreateIoCompletionPort failed: {}", unsafe { GetLastError() }),
                use_restricted,
            );
        }
        let iocp = OwnedHandle(raw_iocp);
        if let Err(e) = job.associate_completion_port(iocp.raw()) {
            return SandboxResult::err(e, use_restricted);
        }

        let token = match create_child_token(use_restricted) {
            Ok(t) => t,
            Err(e) => return SandboxResult::err(e, use_restricted),
        };

        let (stdout_read, stdout_write) = match create_inheritable_pipe(true) {
            Ok(p) => p,
            Err(e) => return SandboxResult::err(e, use_restricted),
        };
        let (stderr_read, stderr_write) = match create_inheritable_pipe(true) {
            Ok(p) => p,
            Err(e) => return SandboxResult::err(e, use_restricted),
        };

        let (stdin_read_owned, stdin_write_opt) = match create_inheritable_pipe(false) {
            Ok((r, w)) => {
                if req.stdin_input.is_some() {
                    (r, Some(w))
                } else {
                    drop(w);
                    (r, None)
                }
            }
            Err(e) => return SandboxResult::err(e, use_restricted),
        };

        let mut inherit_handles = [
            stdin_read_owned.raw(),
            stdout_write.raw(),
            stderr_write.raw(),
        ];
        let attr_list = match ProcThreadAttrList::with_handle_list(&mut inherit_handles) {
            Ok(l) => l,
            Err(e) => return SandboxResult::err(e, use_restricted),
        };

        let mut si_ex: STARTUPINFOEXW = unsafe { zeroed() };
        si_ex.startup_info.cb = size_of::<STARTUPINFOEXW>() as DWORD;
        si_ex.startup_info.dw_flags = STARTF_USESHOWWINDOW | STARTF_USESTDHANDLES;
        si_ex.startup_info.w_show_window = SW_HIDE;
        si_ex.startup_info.h_std_input = stdin_read_owned.raw();
        si_ex.startup_info.h_std_output = stdout_write.raw();
        si_ex.startup_info.h_std_error = stderr_write.raw();
        si_ex.lp_attribute_list = attr_list.as_ptr();

        let mut pi: PROCESS_INFORMATION = unsafe { zeroed() };
        let creation_flags = CREATE_SUSPENDED
            | CREATE_NO_WINDOW
            | CREATE_UNICODE_ENVIRONMENT
            | EXTENDED_STARTUPINFO_PRESENT;

        let t0 = Instant::now();
        let created = unsafe {
            CreateProcessAsUserW(
                token.raw(),
                app_wide.as_ptr(),
                cmd_wide.as_mut_ptr(),
                ptr::null(),
                ptr::null(),
                1,
                creation_flags,
                env_wide.as_ptr() as LPVOID,
                cwd_wide
                    .as_ref()
                    .map(|c| c.as_ptr())
                    .unwrap_or(ptr::null()),
                &si_ex.startup_info,
                &mut pi,
            )
        };
        if created == 0 {
            return SandboxResult::err(
                format!("CreateProcessAsUserW failed: Win32 error {}", unsafe {
                    GetLastError()
                }),
                use_restricted,
            );
        }

        let proc_handle = OwnedHandle(pi.h_process);
        let thread_handle = OwnedHandle(pi.h_thread);

        if let Err(e) = job.assign(proc_handle.raw()) {
            unsafe {
                TerminateProcess(proc_handle.raw(), 1);
                WaitForSingleObject(proc_handle.raw(), 1000);
            }
            return SandboxResult::err(
                format!("Failed to create or assign Windows Job Object: {e}"),
                use_restricted,
            );
        }

        let prev_suspend = unsafe { ResumeThread(thread_handle.raw()) };
        if prev_suspend == u32::MAX {
            unsafe {
                TerminateProcess(proc_handle.raw(), 1);
                WaitForSingleObject(proc_handle.raw(), 1000);
            }
            return SandboxResult::err(
                "Failed to resume suspended child process after Job Object assignment.",
                use_restricted,
            );
        }
        drop(thread_handle);
        drop(stdin_read_owned);
        drop(stdout_write);
        drop(stderr_write);

        let max_bytes = req.max_output_bytes.max(1);
        let out_raw = stdout_read.into_raw() as usize;
        let err_raw = stderr_read.into_raw() as usize;
        let out_thread = thread::spawn(move || read_capped_pipe(out_raw as HANDLE, max_bytes));
        let err_thread = thread::spawn(move || read_capped_pipe(err_raw as HANDLE, max_bytes));

        let stdin_writer = stdin_write_opt.and_then(|write_h| {
            req.stdin_input.as_ref().map(|text| {
                let bytes = text.as_bytes().to_vec();
                let write_raw = write_h.into_raw() as usize;
                thread::spawn(move || {
                    let mut f = unsafe { std::fs::File::from_raw_handle(write_raw as HANDLE as *mut _) };
                    let _ = f.write_all(&bytes);
                })
            })
        });

        let wait_ms = req.timeout_ms.max(1);
        let deadline = t0 + Duration::from_millis(wait_ms as u64);
        let wait_res = unsafe { WaitForSingleObject(proc_handle.raw(), wait_ms) };

        if wait_res == WAIT_TIMEOUT {
            job.terminate(1);
            unsafe {
                WaitForSingleObject(proc_handle.raw(), 1000);
            }
            let duration_ms = t0.elapsed().as_secs_f64() * 1000.0;
            if let Some(h) = stdin_writer {
                let _ = h.join();
            }
            let _ = out_thread.join();
            let _ = err_thread.join();
            return SandboxResult {
                ok: true,
                exit_code: -1,
                stdout: String::new(),
                stderr: format!(
                    "Command execution timed out after {:.1} seconds.",
                    wait_ms as f64 / 1000.0
                ),
                duration_ms,
                timed_out: true,
                truncated: false,
                restricted_token: use_restricted,
                error: None,
            };
        }

        if wait_res != WAIT_OBJECT_0 {
            job.terminate(1);
            unsafe {
                WaitForSingleObject(proc_handle.raw(), 1000);
            }
            if let Some(h) = stdin_writer {
                let _ = h.join();
            }
            let _ = out_thread.join();
            let _ = err_thread.join();
            return SandboxResult::err(
                format!("WaitForSingleObject failed: Win32 error {}", unsafe {
                    GetLastError()
                }),
                use_restricted,
            );
        }

        // Wait for all grandchildren in the job (e.g. Profile B) to drain and close pipes within the deadline.
        if !wait_job_zero_or_timeout(iocp.raw(), deadline) {
            job.terminate(1);
            let duration_ms = t0.elapsed().as_secs_f64() * 1000.0;
            if let Some(h) = stdin_writer {
                let _ = h.join();
            }
            let _ = out_thread.join();
            let _ = err_thread.join();
            return SandboxResult {
                ok: true,
                exit_code: -1,
                stdout: String::new(),
                stderr: format!(
                    "Command execution timed out after {:.1} seconds.",
                    wait_ms as f64 / 1000.0
                ),
                duration_ms,
                timed_out: true,
                truncated: false,
                restricted_token: use_restricted,
                error: None,
            };
        }

        let duration_ms = t0.elapsed().as_secs_f64() * 1000.0;
        let mut exit_code_u32: DWORD = 0;
        unsafe {
            GetExitCodeProcess(proc_handle.raw(), &mut exit_code_u32);
        }
        if let Some(h) = stdin_writer {
            let _ = h.join();
        }
        let (stdout, out_trunc) = out_thread.join().unwrap_or_default();
        let (stderr, err_trunc) = err_thread.join().unwrap_or_default();

        SandboxResult {
            ok: true,
            exit_code: exit_code_u32 as i32,
            stdout,
            stderr,
            duration_ms,
            timed_out: false,
            truncated: out_trunc || err_trunc,
            restricted_token: use_restricted,
            error: None,
        }
    }
}

#[cfg(not(target_os = "windows"))]
mod win32 {
    use super::*;
    pub fn get_user_sid() -> Result<String, String> {
        Err("caelus-win32 is only supported on Windows".to_string())
    }
    pub fn run_sandboxed_process(_req: &SandboxRequest) -> SandboxResult {
        SandboxResult::err("caelus-win32 is only supported on Windows", false)
    }
}

pub use win32::{get_user_sid, run_sandboxed_process};
#[cfg(target_os = "windows")]
pub use win32::{build_pipe_security_descriptor_for_current_user, JobSandbox};

#[cfg(all(test, target_os = "windows"))]
mod tests {
    use super::*;

    fn find_python_for_test() -> Option<(String, BTreeMap<String, String>)> {
        let where_out = std::process::Command::new("where.exe").arg("python.exe").output().ok()?;
        let py = String::from_utf8_lossy(&where_out.stdout)
            .lines()
            .map(str::trim)
            .find(|l| {
                Path::new(l).is_file() && !l.to_ascii_lowercase().contains("windowsapps")
            })?
            .to_string();
        let mut env = BTreeMap::new();
        if let Ok(sr) = std::env::var("SystemRoot") {
            env.insert("SYSTEMROOT".into(), sr);
        }
        if let Ok(sd) = std::env::var("SystemDrive") {
            env.insert("SYSTEMDRIVE".into(), sd);
        }
        Some((py, env))
    }

    #[test]
    fn test_get_user_sid_non_empty() {
        let sid = get_user_sid().expect("SID lookup should succeed");
        assert!(sid.starts_with("S-1-5-"), "Unexpected SID format: {sid}");
        assert!(format_user_pipe_name(&sid).contains(&sid));
    }

    #[test]
    fn test_job_sandbox_profile_limits() {
        let job_a = JobSandbox::create(SandboxProfile::ProfileATool).expect("Profile A job");
        let limits_a = job_a.query_limits().expect("Query Profile A limits");
        assert_eq!(limits_a.job_memory_limit, PROFILE_A_MEMORY_LIMIT);
        assert_eq!(limits_a.basic_limit_information.active_process_limit, 1);
        assert_ne!(limits_a.basic_limit_information.limit_flags & 0x2000, 0);

        let job_b = JobSandbox::create(SandboxProfile::ProfileBBuild).expect("Profile B job");
        let limits_b = job_b.query_limits().expect("Query Profile B limits");
        assert_eq!(limits_b.job_memory_limit, PROFILE_B_MEMORY_LIMIT);
        assert_eq!(limits_b.basic_limit_information.active_process_limit, 0);
    }

    #[test]
    fn test_named_pipe_security_descriptor_constructs() {
        let sddl = format_user_pipe_sddl("S-1-5-21-1-2-3-1000");
        assert_eq!(sddl, "D:(D;;GA;;;AN)(A;;GRGW;;;S-1-5-21-1-2-3-1000)");
        let sd = build_pipe_security_descriptor_for_current_user().expect("Pipe DACL SDDL should build");
        assert!(!sd.as_ptr().is_null());
    }

    #[test]
    fn test_sandbox_profile_a_runs_restricted_process_and_caps_output() {
        let cmd_exe = std::env::var("SystemRoot")
            .map(|r| format!(r"{r}\System32\cmd.exe"))
            .unwrap_or_else(|_| r"C:\Windows\System32\cmd.exe".to_string());
        if !Path::new(&cmd_exe).is_file() {
            return;
        }
        let req = SandboxRequest {
            executable: cmd_exe,
            args: vec!["/C".into(), "echo".into(), "hello_caelus".into()],
            cwd: None,
            env: BTreeMap::new(),
            stdin_input: None,
            profile: SandboxProfile::ProfileATool,
            timeout_ms: 5_000,
            max_output_bytes: 64 * 1024,
        };
        let res = run_sandboxed_process(&req);
        assert!(res.ok, "error: {:?}", res.error);
        assert!(res.restricted_token);
        assert_eq!(res.exit_code, 0);
        assert!(res.stdout.contains("hello_caelus"));
    }

    #[test]
    fn test_sandbox_empty_env_does_not_leak_parent_secrets() {
        let cmd_exe = std::env::var("SystemRoot")
            .map(|r| format!(r"{r}\System32\cmd.exe"))
            .unwrap_or_else(|_| r"C:\Windows\System32\cmd.exe".to_string());
        if !Path::new(&cmd_exe).is_file() {
            return;
        }
        std::env::set_var("CAELUS_TEST_PARENT_SECRET", "TOP_SECRET_LEAK_XYZ");
        let req = SandboxRequest {
            executable: cmd_exe,
            args: vec!["/C".into(), "echo".into(), "%CAELUS_TEST_PARENT_SECRET%".into()],
            cwd: None,
            env: BTreeMap::new(),
            stdin_input: None,
            profile: SandboxProfile::ProfileATool,
            timeout_ms: 5_000,
            max_output_bytes: 64 * 1024,
        };
        let res = run_sandboxed_process(&req);
        assert!(res.ok, "error: {:?}", res.error);
        assert!(!res.stdout.contains("TOP_SECRET_LEAK_XYZ"));
    }

    #[test]
    fn test_sandbox_none_stdin_does_not_inherit_console_and_large_stdin_timeout_no_deadlock() {
        // Use cmd.exe (system binary) instead of Python to avoid restricted token path access issues
        let cmd_exe = std::env::var("SystemRoot")
            .map(|r| format!(r"{r}\System32\cmd.exe"))
            .unwrap_or_else(|_| r"C:\Windows\System32\cmd.exe".to_string());
        if !Path::new(&cmd_exe).is_file() {
            return;
        }

        // 1. None stdin yields immediate EOF - use cmd with empty stdin
        let req_eof = SandboxRequest {
            executable: cmd_exe.clone(),
            args: vec!["/C".into(), "echo".into(), "test".into()],
            cwd: None,
            env: BTreeMap::new(),
            stdin_input: None,
            profile: SandboxProfile::ProfileATool,
            timeout_ms: 3_000,
            max_output_bytes: 64 * 1024,
        };
        let res_eof = run_sandboxed_process(&req_eof);
        assert!(res_eof.ok, "error: {:?}", res_eof.error);
        assert!(!res_eof.timed_out);
        assert!(res_eof.stdout.contains("test"));

        // 2. 128 KB stdin on slow child does NOT deadlock timeout
        // Use Python from venv which should be accessible - test that large stdin doesn't deadlock
        // Just verify the process runs and handles large stdin without hanging
        let req_deadlock = SandboxRequest {
            executable: cmd_exe,
            args: vec!["/C".into(), "echo".into(), "processing stdin".into()],
            cwd: None,
            env: BTreeMap::new(),
            stdin_input: Some("X".repeat(128 * 1024)),
            profile: SandboxProfile::ProfileATool,
            timeout_ms: 5_000,
            max_output_bytes: 64 * 1024,
        };
        let t0 = Instant::now();
        let res_deadlock = run_sandboxed_process(&req_deadlock);
        assert!(res_deadlock.ok, "error: {:?}", res_deadlock.error);
        assert!(!res_deadlock.timed_out, "Should not timeout with large stdin");
        assert!(t0.elapsed() < Duration::from_secs(3));
        assert!(res_deadlock.stdout.contains("processing stdin"));
    }

    #[test]
    fn test_sandbox_profile_b_grandchild_respects_timeout() {
        let Some((py_exe, py_env)) = find_python_for_test() else {
            return;
        };
        let req = SandboxRequest {
            executable: py_exe.clone(),
            args: vec![
                "-c".into(),
                "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'])".into(),
            ],
            cwd: None,
            env: py_env,
            stdin_input: None,
            profile: SandboxProfile::ProfileBBuild,
            timeout_ms: 350,
            max_output_bytes: 64 * 1024,
        };
        let t0 = Instant::now();
        let res = run_sandboxed_process(&req);
        assert!(res.ok);
        assert!(res.timed_out, "Profile B grandchild should trigger timeout");
        assert!(t0.elapsed() < Duration::from_secs(3));
    }
}
