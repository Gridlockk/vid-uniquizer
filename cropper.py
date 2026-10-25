import os
import re
import subprocess
import sys
import threading
from datetime import datetime
from tkinter import filedialog, messagebox

# Обеспечиваем корректный вывод UTF-8 в консоли Windows
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

# Автоматически подтягиваем пути Winget, чтобы FFmpeg и FFprobe всегда находились
winget_path = os.path.join(os.environ.get('LOCALAPPDATA', ''), r'Microsoft\WinGet\Links')
if winget_path not in os.environ.get('PATH', ''):
    os.environ['PATH'] = os.environ.get('PATH', '') + os.pathsep + winget_path

try:
    import customtkinter as ctk
except ImportError:
    print("Библиотека customtkinter не установлена! Запустите: pip install customtkinter")
    sys.exit(1)

# Настройка темы CustomTkinter
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

def check_nvenc_support():
    """Проверяет доступность аппаратного ускорения NVENC."""
    try:
        startupinfo = None
        if os.name == 'nt':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            
        res = subprocess.run(
            ["ffmpeg", "-f", "lavfi", "-i", "testsrc=duration=1:size=256x256:rate=30", "-c:v", "h264_nvenc", "-f", "null", "-"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=startupinfo,
            timeout=4
        )
        return res.returncode == 0
    except Exception:
        return False

HAS_NVENC = check_nvenc_support()

def parse_time_to_seconds(time_str):
    """
    Конвертирует строку времени в секунды (float).
    Поддерживает форматы:
      - '01:23:45' (ЧЧ:ММ:СС)
      - '02:30' (ММ:СС)
      - '90' или '90.5' (секунды)
    """
    s = str(time_str).strip().replace(',', '.')
    if not s:
        raise ValueError("Время не заполнено")
        
    parts = s.split(':')
    try:
        if len(parts) == 1:
            val = float(parts[0])
            if val < 0:
                raise ValueError
            return val
        elif len(parts) == 2:
            m = int(parts[0])
            sec = float(parts[1])
            if m < 0 or sec < 0:
                raise ValueError
            return m * 60 + sec
        elif len(parts) == 3:
            h = int(parts[0])
            m = int(parts[1])
            sec = float(parts[2])
            if h < 0 or m < 0 or sec < 0:
                raise ValueError
            return h * 3600 + m * 60 + sec
        else:
            raise ValueError
    except Exception:
        raise ValueError(f"Неверный формат времени: '{time_str}'. Используйте ЧЧ:ММ:СС или ММ:СС или секунды")

def format_seconds_to_hms(seconds):
    """Преобразует секунды в красивый вид ЧЧ:ММ:СС."""
    if seconds is None:
        return "--:--:--"
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    return f"{h:02d}:{m:02d}:{s:02d}"

def get_video_info(file_path):
    """Считывает длительность, разрешение и FPS через ffprobe."""
    if not os.path.exists(file_path):
        return None
        
    startupinfo = None
    if os.name == 'nt':
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

    info = {"duration": 0.0, "width": 0, "height": 0, "fps": 0}
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration:stream=width,height,r_frame_rate",
            "-of", "default=noprint_wrappers=1",
            file_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, startupinfo=startupinfo)
        out = res.stdout
        
        # Парсим длительность
        dur_match = re.search(r"duration=([\d\.]+)", out)
        if dur_match:
            info["duration"] = float(dur_match.group(1))
            
        # Парсим разрешение
        w_match = re.search(r"width=(\d+)", out)
        h_match = re.search(r"height=(\d+)", out)
        if w_match and h_match:
            info["width"] = int(w_match.group(1))
            info["height"] = int(h_match.group(1))
            
        # Парсим FPS
        fps_match = re.search(r"r_frame_rate=(\d+)/(\d+)", out)
        if fps_match:
            n, d = float(fps_match.group(1)), float(fps_match.group(2))
            info["fps"] = round(n / d) if d != 0 else 30

        return info
    except Exception:
        return None

def trim_video(input_path, start_str, end_str, output_dir="output", lossless=True, log_callback=print):
    """Обрезает видео от start_str до end_str."""
    if not os.path.exists(input_path):
        log_callback(f"ОШИБКА: Исходный файл не найден: {input_path}")
        return False, None

    try:
        start_sec = parse_time_to_seconds(start_str)
        end_sec = parse_time_to_seconds(end_str)
    except ValueError as e:
        log_callback(f"ОШИБКА: {str(e)}")
        return False, None

    if end_sec <= start_sec:
        log_callback(f"ОШИБКА: Время конца ({end_str}) должно быть больше начала ({start_str})!")
        return False, None

    diff_sec = end_sec - start_sec

    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    base_name = os.path.splitext(os.path.basename(input_path))[0]
    clean_start = str(start_str).replace(':', '').replace('.', '')
    clean_end = str(end_str).replace(':', '').replace('.', '')
    out_filename = f"cut_{base_name}_{clean_start}_{clean_end}_{datetime.now().strftime('%H%M%S')}.mp4"
    output_path = os.path.join(output_dir, out_filename)

    log_callback(f">> Старт нарезки: с {format_seconds_to_hms(start_sec)} до {format_seconds_to_hms(end_sec)} (длина: {format_seconds_to_hms(diff_sec)})")

    startupinfo = None
    if os.name == 'nt':
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

    if lossless:
        # Мгновенная обрезка без перекодирования (Stream Copy)
        log_callback(">> Режим: [БЫСТРО] Мгновенная обрезка без потери качества (-c copy)")
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(start_sec),
            "-to", str(end_sec),
            "-i", input_path,
            "-c", "copy",
            "-avoid_negative_ts", "make_zero",
            output_path
        ]
    else:
        # Покадровая точная обрезка с перекодированием
        if HAS_NVENC:
            log_callback(">> Режим: Точный покадровый рендеринг (NVIDIA NVENC GPU)")
            enc_args = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20"]
        else:
            log_callback(">> Режим: Точный покадровый рендеринг (CPU libx264)")
            enc_args = ["-c:v", "libx264", "-preset", "fast", "-crf", "20"]

        cmd = [
            "ffmpeg", "-y",
            "-ss", str(start_sec),
            "-to", str(end_sec),
            "-i", input_path,
        ] + enc_args + [
            "-c:a", "aac", "-b:a", "192k",
            "-pix_fmt", "yuv420p",
            output_path
        ]

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            startupinfo=startupinfo
        )
        _, stderr = proc.communicate()

        if proc.returncode == 0:
            log_callback(f"УСПЕХ! Видео сохранено:\n   -> {output_path}")
            return True, output_path
        else:
            log_callback("ОШИБКА FFmpeg!")
            if stderr:
                err_lines = [l for l in stderr.strip().splitlines() if l.strip()][-6:]
                for el in err_lines:
                    log_callback(f"  {el}")
            return False, None
    except Exception as e:
        log_callback(f"ОШИБКА: {str(e)}")
        return False, None

class CropperApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("CROPPER PRO — Нарезка Видео")
        self.geometry("580x560")
        self.resizable(False, False)

        self.file_path = ctk.StringVar()
        self.video_duration = 0.0
        self.last_output_path = None

        # Заголовок
        self.lbl_title = ctk.CTkLabel(
            self,
            text="ВИДЕО ОБРЕЗЧИК (CROPPER PRO)",
            font=ctk.CTkFont(size=20, weight="bold")
        )
        self.lbl_title.pack(pady=(15, 10))

        # Карточка выбора файла
        self.frame_file = ctk.CTkFrame(self, corner_radius=10)
        self.frame_file.pack(fill="x", padx=20, pady=5)

        self.lbl_file = ctk.CTkLabel(self.frame_file, text="Выберите исходное видео:", font=ctk.CTkFont(weight="bold"))
        self.lbl_file.pack(anchor="w", padx=10, pady=(6, 0))

        self.entry_file = ctk.CTkEntry(self.frame_file, textvariable=self.file_path, state="readonly", width=410)
        self.entry_file.pack(side="left", padx=10, pady=8)

        self.btn_file = ctk.CTkButton(self.frame_file, text="Обзор...", width=90, command=self.choose_file)
        self.btn_file.pack(side="right", padx=10, pady=8)

        # Информационная плашка видео
        self.lbl_info = ctk.CTkLabel(
            self,
            text="Длительность: --:--:-- | Разрешение: --- | FPS: --",
            font=ctk.CTkFont(size=12, slant="italic"),
            text_color="#9e9e9e"
        )
        self.lbl_info.pack(pady=(2, 6))

        # Карточка таймингов
        self.frame_times = ctk.CTkFrame(self, corner_radius=10)
        self.frame_times.pack(fill="x", padx=20, pady=5)

        # Тайминг начала (ОТ)
        self.lbl_start = ctk.CTkLabel(self.frame_times, text="Начало (ОТ):", font=ctk.CTkFont(weight="bold"))
        self.lbl_start.grid(row=0, column=0, padx=10, pady=8, sticky="w")

        self.entry_start = ctk.CTkEntry(self.frame_times, width=160, placeholder_text="00:00:00 или 01:30")
        self.entry_start.insert(0, "00:00:00")
        self.entry_start.grid(row=0, column=1, padx=5, pady=8)

        self.btn_start_zero = ctk.CTkButton(self.frame_times, text="С начала", width=80, command=lambda: self.set_entry_val(self.entry_start, "00:00:00"))
        self.btn_start_zero.grid(row=0, column=2, padx=5, pady=8)

        # Тайминг конца (ДО)
        self.lbl_end = ctk.CTkLabel(self.frame_times, text="Конец (ДО):", font=ctk.CTkFont(weight="bold"))
        self.lbl_end.grid(row=1, column=0, padx=10, pady=8, sticky="w")

        self.entry_end = ctk.CTkEntry(self.frame_times, width=160, placeholder_text="00:01:30 или 90")
        self.entry_end.grid(row=1, column=1, padx=5, pady=8)

        self.btn_end_max = ctk.CTkButton(self.frame_times, text="До конца", width=80, command=self.set_end_to_max)
        self.btn_end_max.grid(row=1, column=2, padx=5, pady=8)

        # Подсказка по формату
        self.lbl_hint = ctk.CTkLabel(
            self.frame_times,
            text="* Форматы: 01:30 (ММ:СС) | 00:01:30 (ЧЧ:ММ:СС) | 90 (секунды)",
            font=ctk.CTkFont(size=11),
            text_color="#888888"
        )
        self.lbl_hint.grid(row=2, column=0, columnspan=3, padx=10, pady=(0, 6), sticky="w")

        # Настройки режима обрезки
        self.frame_mode = ctk.CTkFrame(self, corner_radius=10)
        self.frame_mode.pack(fill="x", padx=20, pady=5)

        self.lossless_var = ctk.BooleanVar(value=True)
        self.switch_lossless = ctk.CTkSwitch(
            self.frame_mode,
            text="⚡ Мгновенная обрезка (без перекодирования / 1 секунда)",
            variable=self.lossless_var
        )
        self.switch_lossless.pack(side="left", padx=15, pady=8)

        # Кнопка запуска
        self.btn_run = ctk.CTkButton(
            self,
            text="ОБРЕЗАТЬ И СОХРАНИТЬ",
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#28a745", hover_color="#218838",
            height=38,
            command=self.run_trim
        )
        self.btn_run.pack(fill="x", padx=20, pady=(10, 6))

        # Прогресс бар
        self.progress = ctk.CTkProgressBar(self, mode="indeterminate", height=6)
        self.progress.pack(fill="x", padx=20, pady=(0, 6))
        self.progress.set(0)

        # Лог консоли
        self.log_text = ctk.CTkTextbox(
            self,
            height=110,
            font=ctk.CTkFont(family="Consolas", size=12),
            text_color="#00ff00",
            fg_color="#181818"
        )
        self.log_text.pack(fill="both", padx=20, pady=(0, 8))
        self.log_text.insert("0.0", "Выберите видео, укажите тайминги 'ОТ' и 'ДО' и нажмите кнопку.\n")
        self.log_text.configure(state="disabled")

        # Нижняя плашка действий (Открыть папку)
        self.btn_open_folder = ctk.CTkButton(
            self,
            text="📁 Открыть папку с результатом",
            width=200,
            fg_color="#343a40", hover_color="#495057",
            command=self.open_output_folder
        )
        self.btn_open_folder.pack(pady=(0, 10))

    def choose_file(self):
        script_dir = os.path.dirname(os.path.abspath(__file__))
        path = filedialog.askopenfilename(
            title="Выберите видео",
            initialdir=script_dir,
            filetypes=[("Video files", "*.mp4 *.mov *.mkv *.avi *.webm")]
        )
        if path:
            self.file_path.set(path)
            self.log(f">> Выбран файл: {os.path.basename(path)}")
            info = get_video_info(path)
            if info:
                self.video_duration = info["duration"]
                dur_str = format_seconds_to_hms(info["duration"])
                res_str = f"{info['width']}x{info['height']}" if info['width'] else "---"
                fps_str = f"{info['fps']} fps" if info['fps'] else "-- fps"
                self.lbl_info.configure(
                    text=f"Длительность: {dur_str} ({int(info['duration'])} сек) | Разрешение: {res_str} | {fps_str}",
                    text_color="#00bc8c"
                )
                if not self.entry_end.get().strip():
                    self.entry_end.delete(0, "end")
                    self.entry_end.insert(0, dur_str)
            else:
                self.lbl_info.configure(text="Не удалось считать данные ffprobe", text_color="#e74c3c")

    def set_entry_val(self, entry_widget, val):
        entry_widget.delete(0, "end")
        entry_widget.insert(0, val)

    def set_end_to_max(self):
        if self.video_duration > 0:
            dur_str = format_seconds_to_hms(self.video_duration)
            self.set_entry_val(self.entry_end, dur_str)
        else:
            messagebox.showinfo("Инфо", "Сначала выберите видеофайл!")

    def open_output_folder(self):
        out_dir = os.path.abspath("output")
        if not os.path.exists(out_dir):
            os.makedirs(out_dir)
        if os.name == 'nt':
            os.startfile(out_dir)
        else:
            subprocess.run(["xdg-open", out_dir])

    def log(self, message):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def run_trim(self):
        inp = self.file_path.get().strip()
        start = self.entry_start.get().strip()
        end = self.entry_end.get().strip()

        if not inp:
            messagebox.showerror("Ошибка", "Сначала выберите видеофайл!")
            return
        if not start or not end:
            messagebox.showerror("Ошибка", "Заполните тайминги 'ОТ' и 'ДО'!")
            return

        self.btn_run.configure(state="disabled", text="ОБРЕЗКА...", fg_color="#6c757d", hover_color="#6c757d")
        self.progress.start()

        lossless = self.lossless_var.get()

        threading.Thread(
            target=self.worker,
            args=(inp, start, end, lossless),
            daemon=True
        ).start()

    def worker(self, inp, start, end, lossless):
        success, out_path = trim_video(
            inp, start, end,
            output_dir="output",
            lossless=lossless,
            log_callback=self.log
        )
        self.last_output_path = out_path
        self.after(0, self.on_trim_finished, success)

    def on_trim_finished(self, success):
        self.progress.stop()
        self.progress.set(1.0 if success else 0)
        self.btn_run.configure(state="normal", text="ОБРЕЗАТЬ И СОХРАНИТЬ", fg_color="#28a745", hover_color="#218838")
        if success:
            messagebox.showinfo("Успех", "Отрезок успешно вырезан и сохранён в папку output!")

if __name__ == "__main__":
    if len(sys.argv) >= 4:
        # CLI: python cropper.py input.mp4 start end [output_dir]
        src = sys.argv[1]
        st = sys.argv[2]
        en = sys.argv[3]
        out_d = sys.argv[4] if len(sys.argv) > 4 else "output"
        trim_video(src, st, en, output_dir=out_d, log_callback=print)
    else:
        app = CropperApp()
        app.mainloop()
