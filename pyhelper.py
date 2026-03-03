import tkinter as tk
from tkinter import filedialog, Menu, END, DISABLED, NORMAL, StringVar, IntVar, BooleanVar
import ttkbootstrap as ttk
from ttkbootstrap.constants import *
import sys
import threading
import queue
import subprocess
import json
import os
import datetime
import shutil
from pathlib import Path
import importlib.util
import time
import markdown
from tkhtmlview import HTMLLabel

# ---------- 确定基础路径（打包后使用exe所在目录） ----------
if getattr(sys, 'frozen', False):
    BASE_DIR = Path(sys.executable).parent
else:
    BASE_DIR = Path(__file__).parent

CONFIG_FILE = BASE_DIR / "config.json"
CHAT_HISTORY_DIR = BASE_DIR / "chat_history"

try:
    CHAT_HISTORY_DIR.mkdir(exist_ok=True)
except Exception:
    pass

DEFAULT_CONFIG = {
    "theme": "litera",
    "default_mirror": "清华源",
    "models": [],
    "ai_default_open": "new",
    "python_path": ""
}

MIRROR_MAP = {
    "默认": None,
    "清华源": "https://pypi.tuna.tsinghua.edu.cn/simple",
    "阿里云源": "https://mirrors.aliyun.com/pypi/simple/",
    "中科大源": "https://pypi.mirrors.ustc.edu.cn/simple/",
    "腾讯云源": "https://mirrors.cloud.tencent.com/pypi/simple/",
}


class ChatSession:
    """管理单个对话会话"""
    def __init__(self, session_id=None):
        self.session_id = session_id or datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.filepath = CHAT_HISTORY_DIR / f"{self.session_id}.json"
        self.messages = []
        self.model_used = ""
        if session_id:
            self.load()
        else:
            self.save()

    def add_message(self, role, content):
        self.messages.append({"role": role, "content": content})
        self.save()

    def save(self):
        try:
            data = {
                "session_id": self.session_id,
                "model_used": self.model_used,
                "messages": self.messages
            }
            with open(self.filepath, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            raise RuntimeError(f"保存对话失败: {e}")

    def load(self):
        try:
            with open(self.filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.session_id = data["session_id"]
            self.model_used = data.get("model_used", "")
            self.messages = data.get("messages", [])
        except Exception as e:
            raise RuntimeError(f"加载对话失败: {e}")

    def delete(self):
        try:
            if self.filepath.exists():
                self.filepath.unlink()
        except Exception as e:
            raise RuntimeError(f"删除对话失败: {e}")


class NotificationFrame(ttk.Frame):
    """主窗口中央的浮动通知面板，纯文本通知不自动关闭，交互面板按钮点击后自动关闭"""
    def __init__(self, master, title="", width=600, height=400, border_color="danger"):
        super().__init__(master, bootstyle="light", relief=RAISED, borderwidth=2)
        self.master = master
        self.default_width = width
        self.default_height = height
        self.border_color = border_color
        self.result = None
        self.callback = None
        self._create_widgets(title)
        self.place_forget()

    def _create_widgets(self, title):
        if title:
            title_bar = ttk.Frame(self, bootstyle="secondary")
            title_bar.pack(fill=X, padx=1, pady=1)
            lbl_title = ttk.Label(title_bar, text=title, font=("微软雅黑", 12), bootstyle="inverse-secondary")
            lbl_title.pack(side=LEFT, padx=10, pady=5)
            close_btn = ttk.Button(title_bar, text="✕", command=self.hide, bootstyle="secondary-link", width=2)
            close_btn.pack(side=RIGHT, padx=5)
        self.content_frame = ttk.Frame(self, bootstyle="light")
        self.content_frame.pack(fill=BOTH, expand=True, padx=10, pady=10)

    def show_message(self, message, duration=0):  # duration=0 表示不自动关闭
        """显示纯文本消息，需用户手动关闭（通过标题栏的✕）"""
        for widget in self.content_frame.winfo_children():
            widget.destroy()
        text = tk.Text(self.content_frame, wrap=WORD, font=("微软雅黑", 10),
                       bg="white", relief=FLAT, highlightthickness=0)
        text.pack(fill=BOTH, expand=True)
        text.insert(END, message)
        text.config(state=DISABLED)
        scrollbar = ttk.Scrollbar(self.content_frame, orient=VERTICAL, command=text.yview)
        scrollbar.pack(side=RIGHT, fill=Y)
        text.configure(yscrollcommand=scrollbar.set)

        self._center_and_show()
        if duration > 0:
            self.after(duration, self.hide)

    def show_custom(self, content_func, callback=None, width=None, height=None):
        """显示自定义内容面板，内部按钮应调用 hide() 关闭"""
        self.callback = callback
        for widget in self.content_frame.winfo_children():
            widget.destroy()
        if content_func:
            content_func(self.content_frame)
        self._center_and_show(width, height)

    def _center_and_show(self, width=None, height=None):
        self.update_idletasks()
        w = width if width is not None else self.default_width
        h = height if height is not None else self.default_height
        x = (self.master.winfo_width() - w) // 2
        y = (self.master.winfo_height() - h) // 2
        self.place(x=x, y=y, width=w, height=h)
        self.lift()

    def hide(self, result=None):
        self.result = result
        self.place_forget()
        if self.callback:
            self.callback(result)


class App:
    def __init__(self):
        self.config = self.load_config()
        self.theme = self.config.get("theme", "litera")
        self.system_python = self._get_initial_python_path()
        self.root = None
        self.notification = None

        # 主窗口组件
        self.menu_btn = None
        self.current_frame = None

        # 库页面组件
        self.frame_package = None
        self.text_package_status = None
        self.combo_package_source = None
        self.entry_package_install = None

        # 打包页面组件
        self.frame_pack = None
        self.text_pack_status = None
        self.entry_pack_script = None
        self.entry_pack_icon = None
        self.entry_pack_output_dir = None
        self.pack_output_type = None
        self.pack_window_type = None

        # AI页面组件
        self.frame_AI = None
        self.chat_display = None
        self.entry_ai_message = None
        self.combo_ai_model = None
        self.ai_model_list = []
        self.chat_session = None
        self.chat_listbox = None
        self.chat_files = []
        self.deepthink_var = None
        self.search_var = None
        self.current_answer_buffer = []
        self.is_answering = False

        # 设置页面组件
        self.frame_setting = None
        self.text_setting_status = None
        self.combo_setting_theme = None
        self.combo_setting_mirror = None
        self.combo_ai_default = None
        self.model_listbox = None
        self.history_listbox = None
        self.entry_python_path = None

    def _get_initial_python_path(self):
        cfg_path = self.config.get("python_path", "")
        if cfg_path and os.path.exists(cfg_path):
            return cfg_path
        detected = self.detect_system_python()
        if detected:
            return detected
        return sys.executable

    # ---------- 配置管理 ----------
    def load_config(self):
        try:
            if CONFIG_FILE.exists():
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return DEFAULT_CONFIG.copy()

    def save_config(self):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.config, f, indent=2, ensure_ascii=False)
        except Exception as e:
            self.show_notification("错误", f"保存配置失败: {e}")

    # ---------- 系统Python检测 ----------
    def detect_system_python(self):
        if not getattr(sys, 'frozen', False):
            return sys.executable

        try:
            if os.name == 'nt':
                result = subprocess.run(['where', 'python'], capture_output=True, text=True, check=False)
                if result.returncode == 0:
                    lines = result.stdout.strip().splitlines()
                    for line in lines:
                        if 'python.exe' in line.lower() and sys.executable.lower() not in line.lower():
                            return line.strip()
            else:
                for cmd in ['which python3', 'which python']:
                    result = subprocess.run(cmd.split(), capture_output=True, text=True, check=False)
                    if result.returncode == 0:
                        return result.stdout.strip()
        except Exception:
            pass

        if os.name == 'nt':
            for ver in ['312', '311', '310', '39', '38']:
                path = f"C:\\Python{ver}\\python.exe"
                if os.path.exists(path):
                    return path
        else:
            for path in ['/usr/bin/python3', '/usr/local/bin/python3', '/usr/bin/python']:
                if os.path.exists(path):
                    return path
        return None

    def detect_system_python_async(self, callback):
        def task():
            path = self.detect_system_python()
            self.root.after(0, callback, path)
        threading.Thread(target=task, daemon=True).start()

    # ---------- 通用工具 ----------
    def show_notification(self, title, message, duration=0):
        self.notification.show_message(message, duration)

    def hide_all_frames(self):
        if self.current_frame:
            self.current_frame.place_forget()
            self.current_frame = None

    def poll_output(self, q, text_widget):
        try:
            while True:
                item = q.get_nowait()
                if isinstance(item, tuple) and item[0] == "finished":
                    returncode = item[1]
                    text_widget.config(state=NORMAL)
                    text_widget.insert(END, f"\n{'✅ 操作成功' if returncode == 0 else '❌ 操作失败'}")
                    text_widget.config(state=DISABLED)
                    return
                text_widget.config(state=NORMAL)
                text_widget.insert(END, item)
                text_widget.see(END)
                text_widget.config(state=DISABLED)
        except queue.Empty:
            self.root.after(100, self.poll_output, q, text_widget)

    # ---------- 异步获取包列表 ----------
    def get_installed_packages_async(self, callback):
        def task():
            try:
                result = subprocess.run(
                    [self.system_python, "-m", "pip", "list", "--format=json"],
                    capture_output=True, text=True, check=True, encoding='utf-8'
                )
                packages = json.loads(result.stdout)
                pkg_dict = {pkg['name'].lower(): pkg['version'] for pkg in packages}
                self.root.after(0, callback, pkg_dict, None)
            except Exception as e:
                self.root.after(0, callback, None, str(e))
        threading.Thread(target=task, daemon=True).start()

    # ---------- 库页面 ----------
    def create_package_frame(self):
        if self.frame_package:
            return
        self.frame_package = ttk.Frame(self.root)
        self.frame_package.place(relx=0.5, rely=0.55, relwidth=0.9, relheight=0.8, anchor=CENTER)

        left_frame = ttk.Labelframe(self.frame_package, text="已安装的库", bootstyle="info")
        left_frame.place(relx=0.24, rely=0.48, relwidth=0.45, relheight=0.95, anchor=CENTER)

        treeview = ttk.Treeview(left_frame, columns=("name", "version"), show="headings", bootstyle="danger")
        treeview.heading("name", text="名称")
        treeview.heading("version", text="版本")
        treeview.pack(fill=BOTH, expand=True, padx=5, pady=5)

        def update_treeview(packages, error):
            if error:
                self.show_notification("错误", f"加载库列表失败: {error}")
                return
            for lib, ver in packages.items():
                treeview.insert("", END, values=(lib, ver))
        self.get_installed_packages_async(update_treeview)

        right_frame = ttk.Frame(self.frame_package)
        right_frame.place(relx=0.73, rely=0.48, relwidth=0.5, relheight=0.95, anchor=CENTER)

        info_frame = ttk.Labelframe(right_frame, text="Python信息", bootstyle="info")
        info_frame.pack(fill=X, pady=(0,10))
        text_info = ttk.Text(info_frame, height=4)
        text_info.pack(fill=BOTH, padx=5, pady=5)
        text_info.insert(END, f"Python版本: {sys.version.split('(',1)[0]}\n"
                               f"当前解释器: {self.system_python}")
        text_info.config(state=DISABLED)

        install_frame = ttk.Labelframe(right_frame, text="安装/卸载库", bootstyle="info")
        install_frame.pack(fill=BOTH, expand=True)

        input_frame = ttk.Frame(install_frame)
        input_frame.pack(fill=X, padx=5, pady=5)
        self.entry_package_install = ttk.Entry(input_frame, bootstyle="danger")
        self.entry_package_install.pack(side=LEFT, fill=X, expand=True)
        self.combo_package_source = ttk.Combobox(input_frame, values=list(MIRROR_MAP.keys()),
                                                  state="readonly", bootstyle="danger", width=12)
        self.combo_package_source.pack(side=LEFT, padx=(5,0))
        self.combo_package_source.current(0)

        btn_frame = ttk.Frame(install_frame)
        btn_frame.pack(fill=X, padx=5, pady=5)
        ttk.Button(btn_frame, text="安装", bootstyle="danger_outline",
                   command=lambda: self.install_package(self.entry_package_install.get(), True)).pack(side=LEFT, padx=5)
        ttk.Button(btn_frame, text="卸载", bootstyle="danger_outline",
                   command=lambda: self.install_package(self.entry_package_install.get(), False)).pack(side=LEFT, padx=5)

        self.text_package_status = ttk.Text(install_frame, height=10, state=DISABLED)
        self.text_package_status.pack(fill=BOTH, expand=True, padx=5, pady=5)

    def package(self):
        self.hide_all_frames()
        self.create_package_frame()
        self.frame_package.place(relx=0.5, rely=0.55, relwidth=0.9, relheight=0.8, anchor=CENTER)
        self.current_frame = self.frame_package
        self.menu_btn.config(text="库")

    def install_package(self, pkg_name, install_mode):
        if not pkg_name.strip():
            return
        mirror_name = self.combo_package_source.get()
        mirror_url = MIRROR_MAP.get(mirror_name)

        self.text_package_status.config(state=NORMAL)
        self.text_package_status.delete("1.0", END)
        self.text_package_status.config(state=DISABLED)

        cmd = [self.system_python, "-m", "pip"]
        if install_mode:
            cmd += ["install", pkg_name]
            if mirror_url:
                cmd += ["--index-url", mirror_url]
        else:
            cmd += ["uninstall", pkg_name, "-y"]

        output_queue = queue.Queue()
        def target():
            try:
                process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding='utf-8',
                    bufsize=1
                )
                for line in process.stdout:
                    output_queue.put(line)
                process.wait()
                output_queue.put(("finished", process.returncode))
            except Exception as e:
                output_queue.put(f"子进程异常: {e}\n")
                output_queue.put(("finished", 1))
        threading.Thread(target=target, daemon=True).start()
        self.poll_output(output_queue, self.text_package_status)

    # ---------- 打包页面 ----------
    def create_pack_frame(self):
        if self.frame_pack:
            return
        self.pack_output_type = IntVar(self.root, value=0)
        self.pack_window_type = IntVar(self.root, value=0)

        self.frame_pack = ttk.Frame(self.root)

        settings_frame = ttk.Labelframe(self.frame_pack, text="打包设置", bootstyle="info")
        settings_frame.pack(fill=BOTH, expand=True, padx=10, pady=10)

        row = 0
        ttk.Label(settings_frame, text="输出类型:").grid(row=row, column=0, padx=5, pady=5, sticky=W)
        ttk.Radiobutton(settings_frame, text="单文件", variable=self.pack_output_type, value=0, bootstyle="danger").grid(row=row, column=1, sticky=W)
        ttk.Radiobutton(settings_frame, text="单目录", variable=self.pack_output_type, value=1, bootstyle="danger").grid(row=row, column=2, sticky=W)
        row += 1

        ttk.Label(settings_frame, text="窗口类型:").grid(row=row, column=0, padx=5, pady=5, sticky=W)
        ttk.Radiobutton(settings_frame, text="控制台程序", variable=self.pack_window_type, value=0, bootstyle="danger").grid(row=row, column=1, sticky=W)
        ttk.Radiobutton(settings_frame, text="窗口程序", variable=self.pack_window_type, value=1, bootstyle="danger").grid(row=row, column=2, sticky=W)
        row += 1

        ttk.Label(settings_frame, text="脚本/项目路径:").grid(row=row, column=0, padx=5, pady=5, sticky=W)
        self.entry_pack_script = ttk.Entry(settings_frame, width=50, bootstyle="danger")
        self.entry_pack_script.grid(row=row, column=1, padx=5, pady=5, sticky=W, columnspan=2)
        ttk.Button(settings_frame, text="浏览...", bootstyle="danger-outline",
                   command=self.browse_script).grid(row=row, column=3, padx=5)
        row += 1

        ttk.Label(settings_frame, text="图标路径(可选):").grid(row=row, column=0, padx=5, pady=5, sticky=W)
        self.entry_pack_icon = ttk.Entry(settings_frame, width=50, bootstyle="danger")
        self.entry_pack_icon.grid(row=row, column=1, padx=5, pady=5, sticky=W, columnspan=2)
        ttk.Button(settings_frame, text="浏览...", bootstyle="danger-outline",
                   command=lambda: self.browse_file(self.entry_pack_icon, [("图标文件", "*.ico")])).grid(row=row, column=3, padx=5)
        row += 1

        ttk.Label(settings_frame, text="输出目录:").grid(row=row, column=0, padx=5, pady=5, sticky=W)
        self.entry_pack_output_dir = ttk.Entry(settings_frame, width=50, bootstyle="danger")
        self.entry_pack_output_dir.grid(row=row, column=1, padx=5, pady=5, sticky=W, columnspan=2)
        ttk.Button(settings_frame, text="浏览...", bootstyle="danger-outline",
                   command=lambda: self.browse_directory(self.entry_pack_output_dir)).grid(row=row, column=3, padx=5)
        row += 1

        ttk.Button(settings_frame, text="开始打包", bootstyle="danger_outline",
                   command=self.pack_project).grid(row=row, column=0, columnspan=4, pady=10)
        row += 1

        output_frame = ttk.Labelframe(self.frame_pack, text="打包输出", bootstyle="info")
        output_frame.pack(fill=BOTH, expand=True, padx=10, pady=10)
        self.text_pack_status = ttk.Text(output_frame, state=DISABLED)
        self.text_pack_status.pack(fill=BOTH, expand=True, padx=5, pady=5)

    def browse_script(self):
        if self.pack_output_type.get() == 0:
            filename = filedialog.askopenfilename(filetypes=[("Python文件", "*.py")])
        else:
            filename = filedialog.askdirectory()
        if filename:
            self.entry_pack_script.delete(0, END)
            self.entry_pack_script.insert(0, filename)

    def browse_file(self, entry, filetypes):
        filename = filedialog.askopenfilename(filetypes=filetypes)
        if filename:
            entry.delete(0, END)
            entry.insert(0, filename)

    def browse_directory(self, entry):
        directory = filedialog.askdirectory()
        if directory:
            entry.delete(0, END)
            entry.insert(0, directory)

    def check_pyinstaller(self):
        return importlib.util.find_spec("PyInstaller") is not None

    def install_pyinstaller(self, output_queue):
        cmd = [self.system_python, "-m", "pip", "install", "pyinstaller"]
        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                bufsize=1
            )
            for line in process.stdout:
                output_queue.put(line)
            process.wait()
            return process.returncode
        except Exception as e:
            output_queue.put(f"安装 PyInstaller 失败: {e}\n")
            return 1

    def pack_project(self):
        script = self.entry_pack_script.get().strip()
        icon = self.entry_pack_icon.get().strip()
        output_dir = self.entry_pack_output_dir.get().strip()
        output_type = self.pack_output_type.get()
        window_type = self.pack_window_type.get()

        if not script:
            self.show_notification("错误", "请选择要打包的脚本或项目目录")
            return
        if output_type == 0 and not script.endswith('.py'):
            self.show_notification("错误", "单文件模式必须选择一个 .py 文件")
            return
        if output_type == 1 and not os.path.isdir(script):
            self.show_notification("错误", "单目录模式必须选择一个有效的项目目录")
            return
        if not output_dir:
            self.show_notification("错误", "必须指定输出目录")
            return
        try:
            os.makedirs(output_dir, exist_ok=True)
        except Exception as e:
            self.show_notification("错误", f"无法创建输出目录: {e}")
            return
        if icon and not os.path.isfile(icon):
            self.show_notification("错误", f"图标文件不存在: {icon}")
            return

        if not self.check_pyinstaller():
            self.show_pyinstaller_confirm()
            return

        self.run_pack(script, icon, output_dir, output_type, window_type)

    def show_pyinstaller_confirm(self):
        def content_func(parent):
            ttk.Label(parent, text="未检测到 PyInstaller，是否现在安装？", font=("微软雅黑", 10)).pack(padx=20, pady=20)
            btn_frame = ttk.Frame(parent)
            btn_frame.pack(pady=10)
            ttk.Button(btn_frame, text="安装", bootstyle="success",
                       command=lambda: self.do_install_pyinstaller()).pack(side=LEFT, padx=5)
            ttk.Button(btn_frame, text="跳过", bootstyle="secondary",
                       command=self.notification.hide).pack(side=LEFT, padx=5)
        self.notification.show_custom(content_func, width=600, height=200)

    def do_install_pyinstaller(self):
        self.notification.hide()
        self.text_pack_status.config(state=NORMAL)
        self.text_pack_status.delete("1.0", END)
        self.text_pack_status.insert(END, "正在安装 PyInstaller...\n")
        self.text_pack_status.config(state=DISABLED)
        output_queue = queue.Queue()
        def install_task():
            returncode = self.install_pyinstaller(output_queue)
            output_queue.put(("finished", returncode))
        threading.Thread(target=install_task, daemon=True).start()
        self.poll_output(output_queue, self.text_pack_status)

    def run_pack(self, script, icon, output_dir, output_type, window_type):
        cmd = [self.system_python, "-m", "PyInstaller", "--clean"]
        cmd.append("--onefile" if output_type == 0 else "--onedir")
        if window_type == 1:
            cmd.append("--noconsole")
        if icon:
            cmd.extend(["--icon", icon])
        cmd.extend(["--distpath", output_dir, script])

        self.text_pack_status.config(state=NORMAL)
        self.text_pack_status.delete("1.0", END)
        self.text_pack_status.config(state=DISABLED)

        output_queue = queue.Queue()
        def target():
            try:
                process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding='utf-8',
                    bufsize=1
                )
                for line in process.stdout:
                    output_queue.put(line)
                process.wait()
                if process.returncode == 0:
                    try:
                        build_dir = Path.cwd() / "build"
                        if build_dir.exists():
                            shutil.rmtree(build_dir)
                            output_queue.put("已删除 build 目录\n")
                        spec_file = Path.cwd() / (Path(script).stem + ".spec")
                        if spec_file.exists():
                            spec_file.unlink()
                            output_queue.put("已删除 .spec 文件\n")
                    except Exception as e:
                        output_queue.put(f"清理时出错: {e}\n")
                output_queue.put(("finished", process.returncode))
            except Exception as e:
                output_queue.put(f"打包过程异常: {e}\n")
                output_queue.put(("finished", 1))
        threading.Thread(target=target, daemon=True).start()
        self.poll_output(output_queue, self.text_pack_status)

    def pack(self):
        self.hide_all_frames()
        self.create_pack_frame()
        self.frame_pack.place(relx=0.5, rely=0.55, relwidth=0.9, relheight=0.8, anchor=CENTER)
        self.current_frame = self.frame_pack
        self.menu_btn.config(text="打包")

    # ---------- AI 会话管理 ----------
    def get_all_sessions(self):
        files = sorted(CHAT_HISTORY_DIR.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
        sessions = []
        for f in files:
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                preview = data["messages"][0]["content"][:30] + "..." if data.get("messages") else "空对话"
                sessions.append({"id": data["session_id"], "preview": preview, "file": f})
            except Exception:
                continue
        return sessions

    def refresh_chat_listbox(self):
        if not self.chat_listbox:
            return
        self.chat_listbox.delete(0, END)
        self.chat_files = self.get_all_sessions()
        for s in self.chat_files:
            self.chat_listbox.insert(END, f"{s['id']} - {s['preview']}")

    def load_chat_session(self, session_id):
        try:
            self.chat_session = ChatSession(session_id)
            self.update_chat_display()
            if self.chat_session.model_used and self.chat_session.model_used in self.combo_ai_model['values']:
                self.combo_ai_model.set(self.chat_session.model_used)
        except Exception as e:
            self.show_notification("错误", f"加载会话失败: {e}")

    def new_chat_session(self):
        try:
            self.chat_session = ChatSession()
            self.update_chat_display()
            self.refresh_chat_listbox()
        except Exception as e:
            self.show_notification("错误", f"创建新会话失败: {e}")

    def delete_chat_session(self, session_id):
        try:
            sess = ChatSession(session_id)
            sess.delete()
            self.refresh_chat_listbox()
            remaining = self.get_all_sessions()
            if remaining:
                self.load_chat_session(remaining[0]['id'])
            else:
                self.new_chat_session()
        except Exception as e:
            self.show_notification("错误", f"删除会话失败: {e}")

    def build_conversation_html(self):
        html_parts = []
        for msg in self.chat_session.messages:
            role = "👤 我" if msg["role"] == "user" else "🤖 AI"
            content_html = markdown.markdown(msg["content"], extensions=['extra', 'codehilite'])
            html_parts.append(f"<p><b>{role}:</b> {content_html}</p>")
        if self.current_answer_buffer:
            answer_text = "".join(self.current_answer_buffer)
            html_parts.append(f"<p><b>🤖 AI:</b> {markdown.markdown(answer_text, extensions=['extra', 'codehilite'])}</p>")
        return "<div style='font-family: 微软雅黑; font-size: 11pt;'>" + "".join(html_parts) + "</div>"

    def update_chat_display(self):
        try:
            html = self.build_conversation_html()
            self.chat_display.set_html(html)
            self.chat_display.yview_moveto(1.0)
        except Exception as e:
            self.show_notification("错误", f"更新显示失败: {e}")

    # ---------- AI 页面 ----------
    def create_AI_frame(self):
        if self.frame_AI:
            return
        self.frame_AI = ttk.Frame(self.root)

        left_frame = ttk.Labelframe(self.frame_AI, text="历史对话", bootstyle="info")
        left_frame.place(relx=0.12, rely=0.5, relwidth=0.2, relheight=0.9, anchor=CENTER)

        self.chat_listbox = tk.Listbox(left_frame)
        self.chat_listbox.pack(fill=BOTH, expand=True, padx=5, pady=5)
        scrollbar = ttk.Scrollbar(self.chat_listbox, orient=VERTICAL, command=self.chat_listbox.yview)
        self.chat_listbox.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=RIGHT, fill=Y)
        self.chat_listbox.bind('<<ListboxSelect>>', self.on_chat_listbox_select)

        ttk.Button(left_frame, text="新建对话", bootstyle="danger-outline", command=self.new_chat_session).pack(pady=5)
        ttk.Button(left_frame, text="删除所选", bootstyle="danger-outline", command=self.delete_selected_chat).pack(pady=5)

        right_frame = ttk.Frame(self.frame_AI)
        right_frame.place(relx=0.62, rely=0.5, relwidth=0.7, relheight=0.9, anchor=CENTER)
        right_frame.grid_rowconfigure(1, weight=1)
        right_frame.grid_columnconfigure(0, weight=1)

        top_frame = ttk.Frame(right_frame)
        top_frame.grid(row=0, column=0, sticky="ew", padx=5, pady=5)

        ttk.Label(top_frame, text="选择模型:").pack(side=LEFT, padx=5)
        self.combo_ai_model = ttk.Combobox(top_frame, values=[], state="readonly", bootstyle="danger", width=30)
        self.combo_ai_model.pack(side=LEFT, padx=5)

        self.deepthink_var = BooleanVar(value=False)
        self.search_var = BooleanVar(value=False)
        ttk.Checkbutton(top_frame, text="深度思考", variable=self.deepthink_var, bootstyle="danger").pack(side=LEFT, padx=10)
        ttk.Checkbutton(top_frame, text="联网搜索", variable=self.search_var, bootstyle="danger").pack(side=LEFT, padx=10)

        self.chat_display = HTMLLabel(right_frame, html="", font=("微软雅黑", 11))
        self.chat_display.grid(row=1, column=0, sticky="nsew", padx=5, pady=5)

        bottom_frame = ttk.Frame(right_frame)
        bottom_frame.grid(row=2, column=0, sticky="ew", padx=5, pady=5)
        self.entry_ai_message = ttk.Entry(bottom_frame, bootstyle="danger", font=("微软雅黑", 12))
        self.entry_ai_message.pack(side=LEFT, fill=X, expand=True, padx=5, ipady=8)
        ttk.Button(bottom_frame, text="发送", bootstyle="danger_outline",
                   command=self.send_message, width=10).pack(side=LEFT, padx=5, ipady=10)

        self.update_ai_model_list()
        self.refresh_chat_listbox()
        default_open = self.config.get("ai_default_open", "new")
        sessions = self.get_all_sessions()
        if default_open == "latest" and sessions:
            self.load_chat_session(sessions[0]['id'])
        else:
            self.new_chat_session()

    def on_chat_listbox_select(self, event):
        selection = self.chat_listbox.curselection()
        if selection:
            idx = selection[0]
            self.load_chat_session(self.chat_files[idx]['id'])

    def delete_selected_chat(self):
        selection = self.chat_listbox.curselection()
        if not selection:
            return
        session_id = self.chat_files[selection[0]]['id']
        def confirm(parent):
            ttk.Label(parent, text="确定删除该对话吗？").pack(padx=20, pady=20)
            btn_frame = ttk.Frame(parent)
            btn_frame.pack(pady=10)
            ttk.Button(btn_frame, text="是", bootstyle="danger",
                       command=lambda: self.do_delete_chat(session_id)).pack(side=LEFT, padx=5)
            ttk.Button(btn_frame, text="否", bootstyle="secondary",
                       command=self.notification.hide).pack(side=LEFT, padx=5)
        self.notification.show_custom(confirm, width=400, height=200)

    def do_delete_chat(self, session_id):
        self.notification.hide()
        self.delete_chat_session(session_id)

    def update_ai_model_list(self):
        self.ai_model_list = self.config.get("models", [])
        self.combo_ai_model['values'] = [m["name"] for m in self.ai_model_list]
        if self.ai_model_list:
            self.combo_ai_model.current(0)

    def send_message(self):
        if not self.chat_session:
            self.new_chat_session()
        user_msg = self.entry_ai_message.get().strip()
        if not user_msg:
            return
        selected_model = self.combo_ai_model.get()
        if not selected_model:
            self.show_notification("提示", "请先选择一个模型")
            return
        model_config = next((m for m in self.ai_model_list if m["name"] == selected_model), None)
        if not model_config:
            return

        try:
            self.chat_session.add_message("user", user_msg)
            self.chat_session.model_used = selected_model
        except Exception as e:
            self.show_notification("错误", f"保存用户消息失败: {e}")
            return

        self.current_answer_buffer = []
        self.is_answering = True
        self.update_chat_display()
        self.entry_ai_message.delete(0, END)

        deepthink = self.deepthink_var.get()
        search = self.search_var.get()
        output_queue = queue.Queue()

        def ai_task():
            try:
                from openai import OpenAI
            except ImportError:
                output_queue.put(("error", "请先安装 openai 库：pip install openai\n"))
                output_queue.put(("finished", 1))
                return

            client = OpenAI(
                api_key=model_config.get("api_key", ""),
                base_url=model_config.get("base_url", "https://api.openai.com/v1")
            )
            try:
                if deepthink:
                    output_queue.put(("think", "<i style='color:gray;'>🧠 深度思考中...</i><br>"))
                    time.sleep(1)
                if search:
                    output_queue.put(("think", "<i style='color:gray;'>🌐 联网搜索中...</i><br>"))
                    time.sleep(1)

                response = client.chat.completions.create(
                    model=model_config.get("model_name", "gpt-3.5-turbo"),
                    messages=self.chat_session.messages,
                    stream=True,
                    timeout=30
                )
                full_reply = ""
                for chunk in response:
                    if chunk.choices[0].delta.content:
                        content = chunk.choices[0].delta.content
                        full_reply += content
                        output_queue.put(("answer", content))
                self.chat_session.add_message("assistant", full_reply)
                output_queue.put(("finished", 0))
            except Exception as e:
                output_queue.put(("error", f"AI 响应错误: {e}\n"))
                output_queue.put(("finished", 1))

        threading.Thread(target=ai_task, daemon=True).start()
        self.poll_ai_output(output_queue)

    def poll_ai_output(self, q):
        try:
            while True:
                item = q.get_nowait()
                if isinstance(item, tuple):
                    if item[0] == "finished":
                        self.current_answer_buffer = []
                        self.is_answering = False
                        self.update_chat_display()
                        return
                    elif item[0] in ("think", "answer", "error"):
                        self.current_answer_buffer.append(item[1])
                        self.update_chat_display()
                else:
                    self.current_answer_buffer.append(item)
                    self.update_chat_display()
        except queue.Empty:
            self.root.after(100, self.poll_ai_output, q)

    def AI(self):
        self.hide_all_frames()
        self.create_AI_frame()
        self.frame_AI.place(relx=0.5, rely=0.55, relwidth=0.9, relheight=0.8, anchor=CENTER)
        self.current_frame = self.frame_AI
        self.menu_btn.config(text="AI")

    # ---------- 设置页面 ----------
    def create_setting_frame(self):
        if self.frame_setting:
            return
        self.frame_setting = ttk.Frame(self.root)

        general_frame = ttk.Labelframe(self.frame_setting, text="通用设置", bootstyle="info")
        general_frame.pack(fill=X, padx=10, pady=10)

        ttk.Label(general_frame, text="主题:").grid(row=0, column=0, padx=5, pady=5, sticky=W)
        self.combo_setting_theme = ttk.Combobox(general_frame, values=["litera", "darkly", "superhero", "cyborg", "vapor"],
                                                state="readonly", bootstyle="danger", width=30)
        self.combo_setting_theme.grid(row=0, column=1, padx=5, pady=5, sticky=W)
        self.combo_setting_theme.set(self.config.get("theme", "litera"))

        ttk.Label(general_frame, text="默认镜像源:").grid(row=1, column=0, padx=5, pady=5, sticky=W)
        self.combo_setting_mirror = ttk.Combobox(general_frame, values=list(MIRROR_MAP.keys()),
                                                 state="readonly", bootstyle="danger", width=30)
        self.combo_setting_mirror.grid(row=1, column=1, padx=5, pady=5, sticky=W)
        self.combo_setting_mirror.set(self.config.get("default_mirror", "清华源"))

        ttk.Label(general_frame, text="AI启动时默认:").grid(row=2, column=0, padx=5, pady=5, sticky=W)
        self.combo_ai_default = ttk.Combobox(general_frame, values=["新对话", "最近对话"],
                                             state="readonly", bootstyle="danger", width=30)
        self.combo_ai_default.grid(row=2, column=1, padx=5, pady=5, sticky=W)
        current_default = self.config.get("ai_default_open", "new")
        self.combo_ai_default.set("新对话" if current_default == "new" else "最近对话")

        # Python解释器路径
        ttk.Label(general_frame, text="Python解释器路径:").grid(row=3, column=0, padx=5, pady=5, sticky=W)
        self.entry_python_path = ttk.Entry(general_frame, width=50, bootstyle="danger")
        self.entry_python_path.grid(row=3, column=1, padx=5, pady=5, sticky=W, columnspan=2)
        self.entry_python_path.insert(0, self.system_python)

        def auto_detect_python():
            detect_btn.config(state=DISABLED, text="检测中...")
            def callback(path):
                detect_btn.config(state=NORMAL, text="自动检测")
                if path:
                    self.entry_python_path.delete(0, END)
                    self.entry_python_path.insert(0, path)
                else:
                    self.show_notification("提示", "未检测到系统Python，请手动输入")
            self.detect_system_python_async(callback)

        detect_btn = ttk.Button(general_frame, text="自动检测", bootstyle="danger-outline",
                                command=auto_detect_python)
        detect_btn.grid(row=3, column=3, padx=5)

        ttk.Button(general_frame, text="保存通用设置", bootstyle="danger_outline",
                   command=self.save_general_settings).grid(row=4, column=0, columnspan=4, pady=10)

        # AI模型管理
        model_frame = ttk.Labelframe(self.frame_setting, text="AI模型管理", bootstyle="info")
        model_frame.pack(fill=BOTH, expand=True, padx=10, pady=10)

        list_frame = ttk.Frame(model_frame)
        list_frame.pack(side=LEFT, fill=BOTH, expand=True, padx=5, pady=5)
        ttk.Label(list_frame, text="已配置模型:").pack(anchor=W)
        self.model_listbox = tk.Listbox(list_frame, height=6, selectmode=SINGLE)
        self.model_listbox.pack(fill=BOTH, expand=True, pady=5)
        scrollbar = ttk.Scrollbar(self.model_listbox, orient=VERTICAL, command=self.model_listbox.yview)
        self.model_listbox.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=RIGHT, fill=Y)

        btn_frame = ttk.Frame(model_frame)
        btn_frame.pack(side=RIGHT, fill=Y, padx=10)
        ttk.Button(btn_frame, text="添加模型", bootstyle="danger-outline", command=self.add_model).pack(pady=5)
        ttk.Button(btn_frame, text="编辑模型", bootstyle="danger-outline", command=self.edit_model).pack(pady=5)
        ttk.Button(btn_frame, text="删除模型", bootstyle="danger-outline", command=self.delete_model).pack(pady=5)

        # 历史会话管理
        hist_frame = ttk.Labelframe(self.frame_setting, text="历史会话管理", bootstyle="info")
        hist_frame.pack(fill=BOTH, expand=True, padx=10, pady=10)

        hist_list_frame = ttk.Frame(hist_frame)
        hist_list_frame.pack(side=LEFT, fill=BOTH, expand=True, padx=5, pady=5)
        ttk.Label(hist_list_frame, text="所有对话:").pack(anchor=W)
        self.history_listbox = tk.Listbox(hist_list_frame, height=6, selectmode=SINGLE)
        self.history_listbox.pack(fill=BOTH, expand=True, pady=5)
        scroll_hist = ttk.Scrollbar(self.history_listbox, orient=VERTICAL, command=self.history_listbox.yview)
        self.history_listbox.configure(yscrollcommand=scroll_hist.set)
        scroll_hist.pack(side=RIGHT, fill=Y)

        btn_hist_frame = ttk.Frame(hist_frame)
        btn_hist_frame.pack(side=RIGHT, fill=Y, padx=10)
        ttk.Button(btn_hist_frame, text="删除所选", bootstyle="danger-outline",
                   command=self.delete_selected_history).pack(pady=5)

        self.refresh_model_listbox()
        self.refresh_history_listbox()

    def refresh_model_listbox(self):
        self.model_listbox.delete(0, END)
        for m in self.config.get("models", []):
            self.model_listbox.insert(END, f"{m['name']} ({m['model_name']})")

    def refresh_history_listbox(self):
        self.history_listbox.delete(0, END)
        for s in self.get_all_sessions():
            self.history_listbox.insert(END, f"{s['id']} - {s['preview']}")

    def add_model(self):
        def content_func(parent):
            fields = [("显示名称", "name"), ("API Key", "api_key"), ("Base URL", "base_url"), ("模型名称", "model_name")]
            entries = {}
            for i, (label, key) in enumerate(fields):
                ttk.Label(parent, text=label + ":").grid(row=i, column=0, padx=5, pady=5, sticky=W)
                ent = ttk.Entry(parent, width=30, bootstyle="danger")
                ent.grid(row=i, column=1, padx=5, pady=5, sticky="ew")
                if key == "base_url":
                    ent.insert(0, "https://api.openai.com/v1")
                elif key == "model_name":
                    ent.insert(0, "gpt-3.5-turbo")
                entries[key] = ent
            parent.columnconfigure(1, weight=1)

            def save():
                new_model = {key: entries[key].get().strip() for key in entries}
                if not new_model["name"] or not new_model["model_name"]:
                    self.show_notification("错误", "显示名称和模型名称不能为空")
                    return
                self.config["models"].append(new_model)
                self.save_config()
                self.refresh_model_listbox()
                self.update_ai_model_list()
                self.notification.hide()
                self.show_notification("成功", "模型添加成功")

            ttk.Button(parent, text="保存", bootstyle="success", command=save).grid(row=len(fields), column=0, padx=5, pady=10)
            ttk.Button(parent, text="取消", bootstyle="danger", command=self.notification.hide).grid(row=len(fields), column=1, padx=5, pady=10)

        self.notification.show_custom(content_func)

    def edit_model(self):
        selection = self.model_listbox.curselection()
        if not selection:
            self.show_notification("提示", "请先选择一个模型")
            return
        idx = selection[0]
        model = self.config["models"][idx]

        def content_func(parent):
            fields = [("显示名称", "name"), ("API Key", "api_key"), ("Base URL", "base_url"), ("模型名称", "model_name")]
            entries = {}
            for i, (label, key) in enumerate(fields):
                ttk.Label(parent, text=label + ":").grid(row=i, column=0, padx=5, pady=5, sticky=W)
                ent = ttk.Entry(parent, width=30, bootstyle="danger")
                ent.grid(row=i, column=1, padx=5, pady=5, sticky="ew")
                ent.insert(0, model.get(key, ""))
                entries[key] = ent
            parent.columnconfigure(1, weight=1)

            def save():
                for key in entries:
                    model[key] = entries[key].get().strip()
                if not model["name"] or not model["model_name"]:
                    self.show_notification("错误", "显示名称和模型名称不能为空")
                    return
                self.save_config()
                self.refresh_model_listbox()
                self.update_ai_model_list()
                self.notification.hide()
                self.show_notification("成功", "模型修改成功")

            ttk.Button(parent, text="保存", bootstyle="success", command=save).grid(row=len(fields), column=0, padx=5, pady=10)
            ttk.Button(parent, text="取消", bootstyle="danger", command=self.notification.hide).grid(row=len(fields), column=1, padx=5, pady=10)

        self.notification.show_custom(content_func)

    def delete_model(self):
        selection = self.model_listbox.curselection()
        if not selection:
            return
        idx = selection[0]
        def confirm(parent):
            ttk.Label(parent, text=f"确定要删除模型 '{self.config['models'][idx]['name']}' 吗？").pack(padx=20, pady=20)
            btn_frame = ttk.Frame(parent)
            btn_frame.pack(pady=10)
            def do_del():
                del self.config["models"][idx]
                self.save_config()
                self.refresh_model_listbox()
                self.update_ai_model_list()
                self.notification.hide()
                self.show_notification("成功", "模型已删除")
            ttk.Button(btn_frame, text="是", bootstyle="danger", command=do_del).pack(side=LEFT, padx=5)
            ttk.Button(btn_frame, text="否", bootstyle="secondary", command=self.notification.hide).pack(side=LEFT, padx=5)
        self.notification.show_custom(confirm, width=400, height=200)

    def delete_selected_history(self):
        selection = self.history_listbox.curselection()
        if not selection:
            return
        idx = selection[0]
        sessions = self.get_all_sessions()
        session_id = sessions[idx]['id']
        def confirm(parent):
            ttk.Label(parent, text="确定删除该对话吗？").pack(padx=20, pady=20)
            btn_frame = ttk.Frame(parent)
            btn_frame.pack(pady=10)
            def do_del():
                try:
                    ChatSession(session_id).delete()
                    self.refresh_history_listbox()
                    if self.chat_session and self.chat_session.session_id == session_id:
                        remaining = self.get_all_sessions()
                        if remaining:
                            self.load_chat_session(remaining[0]['id'])
                        else:
                            self.new_chat_session()
                    self.notification.hide()
                except Exception as e:
                    self.show_notification("错误", f"删除失败: {e}")
            ttk.Button(btn_frame, text="是", bootstyle="danger", command=do_del).pack(side=LEFT, padx=5)
            ttk.Button(btn_frame, text="否", bootstyle="secondary", command=self.notification.hide).pack(side=LEFT, padx=5)
        self.notification.show_custom(confirm, width=400, height=200)

    def save_general_settings(self):
        self.config["theme"] = self.combo_setting_theme.get()
        self.config["default_mirror"] = self.combo_setting_mirror.get()
        ai_default = self.combo_ai_default.get()
        self.config["ai_default_open"] = "new" if ai_default == "新对话" else "latest"

        python_path = self.entry_python_path.get().strip()
        if python_path and os.path.exists(python_path):
            self.config["python_path"] = python_path
            self.system_python = python_path
        else:
            self.config.pop("python_path", None)
            self.system_python = self.detect_system_python() or sys.executable

        self.save_config()
        self.show_notification("成功", "通用设置已保存，重启应用后主题生效")

    def setting(self):
        self.hide_all_frames()
        self.create_setting_frame()
        self.frame_setting.place(relx=0.5, rely=0.55, relwidth=0.9, relheight=0.8, anchor=CENTER)
        self.current_frame = self.frame_setting
        self.menu_btn.config(text="设置")

    # ---------- 主程序 ----------
    def run(self):
        self.root = ttk.Window(themename=self.theme)
        self.root.title("Python Helper")
        self.root.geometry("1500x800")

        self.notification = NotificationFrame(self.root, title="通知", width=600, height=400, border_color="success")

        ttk.Label(self.root, text="Python Helper", font=("Helvetica", 20)).place(relx=0.3, rely=0.1, anchor=CENTER)

        self.menu_btn = ttk.Menubutton(self.root, text="功能", bootstyle="success_outline")
        menu = Menu(self.menu_btn, tearoff=False)
        menu.add_command(label="库", command=self.package)
        menu.add_command(label="打包", command=self.pack)
        menu.add_command(label="AI", command=self.AI)
        menu.add_command(label="设置", command=self.setting)
        self.menu_btn["menu"] = menu
        self.menu_btn.place(relx=0.45, rely=0.1, anchor=CENTER)

        self.package()
        self.root.mainloop()


if __name__ == "__main__":
    App().run()