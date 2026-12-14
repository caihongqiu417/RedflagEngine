"""只记录本次启动的游戏客户区。抽取关键帧供 Forge 回看，完整的操作与状态仍由游戏逐帧写入。"""
import ctypes
import math
from pathlib import Path
import sys
import time

import win32api
import win32con
import win32event
import win32gui
import win32process
import win32ui
from PIL import Image

from playtest import append_event, current, read_json, write_json, writer_lock


def game_window(pid):
    found = []
    def visit(hwnd, _):
        if win32process.GetWindowThreadProcessId(hwnd)[1] == pid and win32gui.GetWindowText(hwnd) in ("Redflag Game", "Redflag Forge"):
            found.append(hwnd)
        return True
    win32gui.EnumWindows(visit, None)
    return found[0] if found else None


def client_image(hwnd):
    _, _, width, height = win32gui.GetClientRect(hwnd)
    handle = win32gui.GetDC(hwnd)
    source = win32ui.CreateDCFromHandle(handle)
    dest = source.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    try:
        bitmap.CreateCompatibleBitmap(source, width, height)
        previous = dest.SelectObject(bitmap)
        try:
            if not ctypes.windll.user32.PrintWindow(hwnd, dest.GetSafeHdc(), 3):
                raise OSError("无法读取这次游戏的窗口。")
            return Image.frombytes("RGB",(width,height),bitmap.GetBitmapBits(True),"raw","BGRX",0,1)
        finally:
            dest.SelectObject(previous)
    finally:
        dest.DeleteDC()
        win32gui.DeleteObject(bitmap.GetHandle())
        win32gui.ReleaseDC(hwnd, handle)


def record(folder: Path, pid: int):
    interval = read_json(folder / "session.json")["capture_interval_s"]
    ctypes.windll.user32.SetProcessDPIAware()
    process = win32api.OpenProcess(win32con.SYNCHRONIZE | win32con.PROCESS_QUERY_INFORMATION, False, pid)
    images = folder / "images"
    images.mkdir(exist_ok=True)
    next_at = time.monotonic()
    last_seq = -1
    try:
        while True:
            # 从上次开始截图时计时。保存 JPEG 已花掉的时间不再重复等待。
            remaining = next_at - time.monotonic()
            wait_ms = max(1, math.ceil(min(remaining, 1.0) * 1000))
            if win32event.WaitForSingleObject(process, wait_ms) != win32con.WAIT_TIMEOUT:
                break
            if time.monotonic() < next_at:
                continue

            frame = current(folder)["frame"]
            hwnd = game_window(pid)
            now = time.monotonic()
            if not frame or not hwnd or frame["seq"] == last_seq:
                # 窗口还没打开或游戏暂停时，不反复读取同一帧。
                next_at = now + min(interval, 0.2)
                continue
            try:
                picture = client_image(hwnd)
            except (OSError, win32gui.error, win32ui.error) as error:
                print(error, flush=True)
                next_at = now + 1.
                continue
            # 截图成功才记下帧号，暂停时即使第一次截图失败也能重试这一帧。
            last_seq = frame["seq"]
            end = current(folder)["frame"] or frame
            size = picture.size
            picture.thumbnail((1280, 720))
            file = images / f"{last_seq:09}.jpg"
            picture.save(file, quality=85)
            entry = {"seq":last_seq,"seq_end":end["seq"],"seconds":frame["seconds"],"image":file.relative_to(folder).as_posix(),
                     "source":"game client","client_size":size}
            with writer_lock(folder):
                append_event(folder / "media.jsonl", entry)
            next_at = now + interval
        status_file = folder / "status.json"
        status = read_json(status_file) if status_file.exists() else {}
        if status.get("state") not in ("stopped","ended"):
            write_json(status_file,{"state":"exited","exit_code":win32process.GetExitCodeProcess(process),"seq":last_seq})
    finally:
        process.Close()


if __name__ == "__main__":
    record(Path(sys.argv[1]), int(sys.argv[2]))
