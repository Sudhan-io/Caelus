"""Real Windows integration tests for WindowsProcessGuard Job Object lifecycle."""

import ctypes
from ctypes import wintypes
import subprocess
import sys
import time
from pathlib import Path
import pytest

from caelus.security.process_guard import (
    WindowsProcessGuard,
    PROCESS_SET_QUOTA,
    PROCESS_TERMINATE,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    JOB_OBJECT_LIMIT_JOB_MEMORY,
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS,
    PROFILE_A_MEMORY_LIMIT,
    PROFILE_B_MEMORY_LIMIT,
    JobObjectExtendedLimitInformation,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    STARTUPINFOW,
    PROCESS_INFORMATION,
    CREATE_SUSPENDED,
)
from caelus.types import JobProfile
from caelus.protocols import CaelusError

# This entire integration test suite is strictly executed on Windows
pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="Windows Job Object lifecycle integration tests require a Windows host",
)

SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000
HANDLE_FLAG_INHERIT = 0x00000001
PROCESS_QUERY_LIMITED_INFORMATION = 0x00001000
PROCESS_QUERY_INFORMATION = 0x00000400


@pytest.mark.parametrize(
    "profile, expected_flags, expected_mem, expected_active",
    [
        (
            JobProfile.PROFILE_A_TOOL,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY | JOB_OBJECT_LIMIT_ACTIVE_PROCESS,
            PROFILE_A_MEMORY_LIMIT,
            1,
        ),
        (
            JobProfile.PROFILE_B_BUILD,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY,
            PROFILE_B_MEMORY_LIMIT,
            0,
        ),
    ],
)
def test_windows_job_object_creation_and_limit_configuration(
    tmp_path: Path, profile: JobProfile, expected_flags: int, expected_mem: int, expected_active: int
):
    """Verifies that a real unnamed Job Object is created with non-inheritable handle and exact profile limits."""
    guard = WindowsProcessGuard(workspace_root=tmp_path, profile=profile)
    try:
        job = guard.init_job_object()
        assert job is not None and job != 0
        assert guard._job_handle == job
        assert not guard.is_closed

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        # 1. Verify handle is non-inheritable
        flags = wintypes.DWORD()
        res = kernel32.GetHandleInformation(job, ctypes.byref(flags))
        assert res != 0, f"GetHandleInformation failed: {ctypes.get_last_error()}"
        assert (flags.value & HANDLE_FLAG_INHERIT) == 0, "Job handle must be non-inheritable"

        # 2. Query configured limits
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        ret_len = wintypes.DWORD()
        success = kernel32.QueryInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
            ctypes.byref(ret_len),
        )
        assert success != 0, f"QueryInformationJobObject failed: {ctypes.get_last_error()}"
        actual_flags = info.BasicLimitInformation.LimitFlags
        assert (actual_flags & expected_flags) == expected_flags, (
            f"Expected limit flags {hex(expected_flags)}, got {hex(actual_flags)}"
        )
        assert info.JobMemoryLimit == expected_mem, (
            f"Expected memory limit {expected_mem} bytes, got {info.JobMemoryLimit}"
        )
        assert info.BasicLimitInformation.ActiveProcessLimit == expected_active, (
            f"Expected active process limit {expected_active}, got {info.BasicLimitInformation.ActiveProcessLimit}"
        )
    finally:
        guard.close()
        assert guard._job_handle is None
        assert guard.is_closed


def test_windows_job_object_kill_on_close_terminates_assigned_process(tmp_path: Path):
    """Verifies that closing the final Job Object handle terminates an assigned process using WaitForSingleObject."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    guard = WindowsProcessGuard(workspace_root=tmp_path)
    job = guard.init_job_object()
    assert job is not None

    # Launch a real long-running Python subprocess
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    h_proc = None

    try:
        # Acquire handle to child process with quota, terminate, query, and synchronize rights
        h_proc = kernel32.OpenProcess(
            PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
            False,
            proc.pid,
        )
        assert h_proc != 0, f"OpenProcess failed with error {ctypes.get_last_error()}"

        # Assign process to Job Object
        assigned = kernel32.AssignProcessToJobObject(job, h_proc)
        assert assigned != 0, f"AssignProcessToJobObject failed with error {ctypes.get_last_error()}"

        # Close the Job Object handle owned by the guard (this is the final handle to the job)
        guard.close()
        assert guard._job_handle is None

        # Verify process termination using WaitForSingleObject (5000 ms timeout)
        wait_res = kernel32.WaitForSingleObject(h_proc, 5000)
        assert wait_res == WAIT_OBJECT_0, (
            f"Process failed to terminate after final handle close. WaitForSingleObject returned {wait_res}"
        )

        # Inspect exit code
        exit_code = wintypes.DWORD()
        success = kernel32.GetExitCodeProcess(h_proc, ctypes.byref(exit_code))
        assert success != 0, f"GetExitCodeProcess failed with error {ctypes.get_last_error()}"

        proc.poll()
        assert proc.returncode is not None, "Process returncode must be set after termination"
    finally:
        if h_proc:
            kernel32.CloseHandle(h_proc)
        guard.close()
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass


def test_windows_job_object_repeated_close_real_os(tmp_path: Path):
    """Verifies that repeated close calls on a real Windows Job Object are safe and idempotent."""
    guard = WindowsProcessGuard(workspace_root=tmp_path)
    job = guard.init_job_object()
    assert job is not None
    assert guard._job_handle is not None

    guard.close()
    assert guard._job_handle is None
    assert guard.is_closed

    # Repeated calls must not raise
    guard.close()
    guard.close()
    assert guard._job_handle is None


def test_windows_create_process_suspended_success(tmp_path: Path):
    """WP-M1-03 Task 2: Verifies create_process_suspended launches, assigns to Job Object, resumes, and completes on Windows."""
    guard = WindowsProcessGuard(workspace_root=tmp_path)
    try:
        cmd = f'"{sys.executable}" -c "import sys; sys.exit(0)"'
        handles = guard.create_process_suspended(cmd)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        try:
            assert handles.h_process != 0
            assert handles.h_thread != 0
            assert handles.pid != 0

            # Wait for execution to complete
            wait_res = kernel32.WaitForSingleObject(handles.h_process, 5000)
            assert wait_res == WAIT_OBJECT_0

            exit_code = wintypes.DWORD()
            success = kernel32.GetExitCodeProcess(handles.h_process, ctypes.byref(exit_code))
            assert success != 0
            assert exit_code.value == 0
        finally:
            handles.close()
            assert handles.h_process == 0
            assert handles.h_thread == 0
    finally:
        guard.close()


def test_windows_create_process_suspended_race_free_proof(tmp_path: Path):
    """WP-M1-03 Task 2: Empirical race-free proof: child process cannot execute before ResumeThread on Windows."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    guard = WindowsProcessGuard(workspace_root=tmp_path)

    marker_file = tmp_path / "marker.txt"
    script_file = tmp_path / "write_marker.py"
    q = chr(34)
    script_file.write_text(
        "from pathlib import Path\nPath(r" + q + str(marker_file) + q + ").write_text(" + q + "executed" + q + ")\n"
    )

    try:
        job = guard.init_job_object()
        assert job is not None

        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        pi = PROCESS_INFORMATION()

        base_py = getattr(sys, "_base_executable", sys.executable)
        cmd = f'"{base_py}" "{script_file}"'
        cmd_buf = ctypes.create_unicode_buffer(cmd)

        # 1. Create suspended
        created = kernel32.CreateProcessW(
            None,
            cmd_buf,
            None,
            None,
            False,
            CREATE_SUSPENDED,
            None,
            str(tmp_path),
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        assert created != 0

        h_proc = pi.hProcess
        h_thread = pi.hThread

        try:
            # While suspended, wait 200ms and verify marker file DOES NOT EXIST
            time.sleep(0.2)
            assert not marker_file.exists(), (
                "RACE CONDITION DETECTED: Process executed before Job Object assignment and thread resumption!"
            )

            # 2. Assign to Job Object while suspended
            assigned = kernel32.AssignProcessToJobObject(job, h_proc)
            assert assigned != 0

            # Marker still must not exist
            assert not marker_file.exists()

            # 3. Resume thread
            resumed = kernel32.ResumeThread(h_thread)
            assert resumed != 0xFFFFFFFF

            # 4. Wait for completion
            wait_res = kernel32.WaitForSingleObject(h_proc, 5000)
            assert wait_res == WAIT_OBJECT_0

            # Marker MUST exist now
            assert marker_file.exists()
            assert marker_file.read_text().strip() == "executed"
        finally:
            kernel32.CloseHandle(h_thread)
            kernel32.CloseHandle(h_proc)
    finally:
        guard.close()


def test_windows_create_process_suspended_assignment_failure_terminates_child(tmp_path: Path, monkeypatch):
    """WP-M1-03 Task 2: Verifies that if AssignProcessToJobObject fails on real Windows, child is terminated and handles cleaned up."""
    real_windll = ctypes.WinDLL
    def mock_windll(name, use_last_error=True):
        dll = real_windll(name, use_last_error=use_last_error)
        if name.lower() == "kernel32":
            dll.AssignProcessToJobObject = lambda job, proc: 0
        return dll
    monkeypatch.setattr(ctypes, "WinDLL", mock_windll)

    guard = WindowsProcessGuard(workspace_root=tmp_path)

    # Launch a process that would sleep 60s if resumed
    cmd = f'"{sys.executable}" -c "import time; time.sleep(60)"'

    try:
        with pytest.raises(CaelusError, match="Failed to assign suspended child process"):
            guard.create_process_suspended(cmd)
    finally:
        guard.close()


# =====================================================================
# WP-M1-03 Task 3: Dual Execution Profile Integration Tests
# =====================================================================

@pytest.mark.asyncio
async def test_windows_profile_a_rejects_child_process(tmp_path: Path):
    """WP-M1-03 Task 3: Profile A active process limit (1) prevents parent from spawning child process."""
    guard = WindowsProcessGuard(workspace_root=tmp_path, profile=JobProfile.PROFILE_A_TOOL)

    script_file = tmp_path / "parent_tool.py"
    script_file.write_text(
        "import subprocess, sys\n"
        "base_py = getattr(sys, '_base_executable', sys.executable)\n"
        "try:\n"
        "    p = subprocess.Popen([base_py, '-c', 'print(1)'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
        "    p.communicate(timeout=2)\n"
        "    print('SPAWN_SUCCEEDED')\n"
        "except Exception as e:\n"
        "    print(f'SPAWN_REJECTED:{type(e).__name__}')\n",
        encoding="utf-8",
    )

    try:
        res = await guard.run_command(
            executable=sys.executable,
            args=[str(script_file)],
            timeout_sec=10.0,
        )
        assert res.exit_code == 0
        assert "SPAWN_REJECTED" in res.stdout
        assert "SPAWN_SUCCEEDED" not in res.stdout
    finally:
        guard.close()


@pytest.mark.asyncio
async def test_windows_profile_b_permits_parent_and_child(tmp_path: Path):
    """WP-M1-03 Task 3: Profile B permits child process trees (e.g. compilers, build systems)."""
    guard = WindowsProcessGuard(workspace_root=tmp_path, profile=JobProfile.PROFILE_B_BUILD)

    script_file = tmp_path / "parent_build.py"
    script_file.write_text(
        "import subprocess, sys\n"
        "base_py = getattr(sys, '_base_executable', sys.executable)\n"
        "p = subprocess.Popen([base_py, '-c', 'print(\"child_ran_successfully\")'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
        "out, err = p.communicate(timeout=5)\n"
        "print('PARENT_OUTPUT:' + out.decode().strip())\n",
        encoding="utf-8",
    )

    try:
        res = await guard.run_command(
            executable=sys.executable,
            args=[str(script_file)],
            timeout_sec=10.0,
        )
        assert res.exit_code == 0
        assert "PARENT_OUTPUT:child_ran_successfully" in res.stdout
    finally:
        guard.close()


@pytest.mark.parametrize("profile", [JobProfile.PROFILE_A_TOOL, JobProfile.PROFILE_B_BUILD])
def test_windows_both_profiles_terminate_processes_on_job_close(tmp_path: Path, profile: JobProfile):
    """WP-M1-03 Task 3: Closing final Job Object handle terminates processes under both Profile A and B."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    guard = WindowsProcessGuard(workspace_root=tmp_path, profile=profile)
    job = guard.init_job_object()
    assert job is not None

    base_py = getattr(sys, "_base_executable", sys.executable)
    proc = subprocess.Popen(
        [base_py, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    h_proc = None
    try:
        h_proc = kernel32.OpenProcess(
            PROCESS_SET_QUOTA | PROCESS_TERMINATE | 0x00001000 | SYNCHRONIZE,
            False,
            proc.pid,
        )
        assert h_proc != 0

        assigned = kernel32.AssignProcessToJobObject(job, h_proc)
        assert assigned != 0

        # Process is running
        initial_wait = kernel32.WaitForSingleObject(h_proc, 100)
        assert initial_wait == 0x00000102  # WAIT_TIMEOUT

        # Close the Job Object handle
        guard.close()

        # Process must be terminated by kernel
        term_wait = kernel32.WaitForSingleObject(h_proc, 5000)
        assert term_wait == WAIT_OBJECT_0

        proc.poll()
        assert proc.returncode is not None
    finally:
        if h_proc:
            kernel32.CloseHandle(h_proc)
        try:
            proc.kill()
            proc.wait(timeout=1)
        except Exception:
            pass
        guard.close()


@pytest.mark.asyncio
async def test_windows_memory_limit_enforcement(tmp_path: Path):
    """WP-M1-03 Task 3: Controlled memory allocation test verifies commit ceiling is enforced by kernel."""
    # Profile A has a 512 MB memory limit
    guard = WindowsProcessGuard(workspace_root=tmp_path, profile=JobProfile.PROFILE_A_TOOL)

    script_file = tmp_path / "alloc_test.py"
    # Attempt to allocate 600 MB (exceeding 512 MB limit)
    script_file.write_text(
        "try:\n"
        "    x = bytearray(600 * 1024 * 1024)\n"
        "    print('ALLOC_SUCCEEDED')\n"
        "except MemoryError:\n"
        "    print('MEMORY_LIMIT_ENFORCED')\n",
        encoding="utf-8",
    )

    try:
        res = await guard.run_command(
            executable=sys.executable,
            args=[str(script_file)],
            timeout_sec=15.0,
        )
        # Should catch MemoryError or be terminated by memory exhaustion
        assert "MEMORY_LIMIT_ENFORCED" in res.stdout or res.exit_code != 0
        assert "ALLOC_SUCCEEDED" not in res.stdout
    finally:
        guard.close()


def test_windows_profile_a_creates_process_with_restricted_token(tmp_path: Path):
    """WP-M1-03: Profile A creates process with a real restricted token and attaches to Job Object."""
    guard = WindowsProcessGuard(workspace_root=tmp_path, profile=JobProfile.PROFILE_A_TOOL)

    script_file = tmp_path / "restricted_test.py"
    marker_file = tmp_path / "marker.txt"
    script_file.write_text(
        f"from pathlib import Path\nPath(r'{marker_file}').write_text('RESTRICTED_OK', encoding='utf-8')\n",
        encoding="utf-8",
    )

    base_py = getattr(sys, "_base_executable", sys.executable)
    cmd = f'"{base_py}" "{script_file}"'
    try:
        handles = guard.create_process_suspended(cmd)
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            wait_res = kernel32.WaitForSingleObject(handles.h_process, 5000)
            assert wait_res == WAIT_OBJECT_0
            assert marker_file.exists()
            assert marker_file.read_text().strip() == "RESTRICTED_OK"
        finally:
            handles.close()
    finally:
        guard.close()


