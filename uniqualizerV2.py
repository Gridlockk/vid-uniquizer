import json
import os
import random
import re
import string
import subprocess
import sys
import threading
import time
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


def generate_random_string(length=8):
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=length))


def check_ffmpeg():
    """Проверяет доступность ffmpeg в системе."""
    try:
        startupinfo = None
        if os.name == 'nt':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            
        subprocess.run(["ffmpeg", "-version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, startupinfo=startupinfo)
        return True
    except Exception:
        return False


def check_nvenc_support():
    """Проверяет, поддерживает ли FFmpeg и видеокарта аппаратное ускорение h264_nvenc."""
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
    Поддерживает: '01:23:45', '02:30', '90', '90.5'
    """
    s = str(time_str).strip().replace(',', '.')
    if not s:
        return None
    parts = s.split(':')
    try:
        if len(parts) == 1:
            val = float(parts[0])
            return max(0.0, val)
        elif len(parts) == 2:
            m = int(parts[0])
            sec = float(parts[1])
            return max(0.0, m * 60 + sec)
        elif len(parts) == 3:
            h = int(parts[0])
            m = int(parts[1])
            sec = float(parts[2])
            return max(0.0, h * 3600 + m * 60 + sec)
    except Exception:
        raise ValueError(f"Неверный формат времени: '{time_str}'. Используйте ЧЧ:ММ:СС или ММ:СС или секунды")
    return None


def format_seconds_to_hms(seconds):
    """Преобразует секунды в ЧЧ:ММ:СС."""
    if seconds is None:
        return "--:--:--"
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def get_media_info(file_path):
    """
    Считывает метаданные видеофайла через ffprobe:
    длительность, разрешение, fps, наличие аудио и видео потоков.
    """
    if not file_path or not os.path.exists(file_path):
        return None
        
    startupinfo = None
    if os.name == 'nt':
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

    info = {
        "duration": 0.0,
        "width": 0,
        "height": 0,
        "fps": 30,
        "has_video": False,
        "has_audio": False,
        "video_codec": "",
        "audio_codec": ""
    }

    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate:format=duration",
            "-of", "json",
            file_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, startupinfo=startupinfo)
        if res.returncode == 0 and res.stdout:
            data = json.loads(res.stdout)
            format_info = data.get("format", {})
            if "duration" in format_info:
                try:
                    info["duration"] = float(format_info["duration"])
                except Exception:
                    pass

            for s in data.get("streams", []):
                ctype = s.get("codec_type")
                if ctype == "video" and not info["has_video"]:
                    info["has_video"] = True
                    info["video_codec"] = s.get("codec_name", "")
                    info["width"] = int(s.get("width", 0) or 0)
                    info["height"] = int(s.get("height", 0) or 0)
                    
                    fps_str = s.get("r_frame_rate", "")
                    if "/" in fps_str:
                        num, den = fps_str.split("/")
                        if float(den) > 0:
                            info["fps"] = round(float(num) / float(den))
                elif ctype == "audio":
                    info["has_audio"] = True
                    info["audio_codec"] = s.get("codec_name", "")

        return info
    except Exception:
        return None


def detect_chroma_color(video_path):
    """
    Автоматически извлекает цвет хромакея из угла (10, 10) первого кадра видео.
    Возвращает строку вида '#54A361' или None.
    """
    if not video_path or not os.path.exists(video_path):
        return None
    try:
        startupinfo = None
        if os.name == 'nt':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        cmd = [
            "ffmpeg", "-v", "error", "-ss", "00:00:00.05", "-i", video_path,
            "-vframes", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, startupinfo=startupinfo, timeout=4)
        if proc.returncode == 0 and len(proc.stdout) >= 30:
            r, g, b = proc.stdout[0], proc.stdout[1], proc.stdout[2]
            if g > r and g > b and g > 40:
                return f"#{r:02X}{g:02X}{b:02X}"
    except Exception:
        pass
    return None


def get_background_music():
    """Ищет аудиофайл для подмешивания в папке bg_music или в корне проекта."""
    bg_dir = "bg_music"
    candidates = []
    if os.path.exists(bg_dir) and os.path.isdir(bg_dir):
        for f in os.listdir(bg_dir):
            if f.lower().endswith(('.mp3', '.ogg', '.wav', '.m4a', '.flac')):
                candidates.append(os.path.join(bg_dir, f))
    if os.path.exists("bg_music.mp3") and "bg_music.mp3" not in candidates:
        candidates.append("bg_music.mp3")
    if os.path.exists("bg_rain.ogg") and "bg_rain.ogg" not in candidates:
        candidates.append("bg_rain.ogg")
        
    return random.choice(candidates) if candidates else None


def get_random_uniqualize_params():
    """
    Генерирует уникальный комплекс параметров анти-детекта:
    геометрия, цвет, гамма, шум, частотные фильтры, питч/темп.
    """
    # 1. Скорость и PTS (1.0 = оригинальный естественный темп и идеальный липсинк 1:1)
    speed = 1.0
    
    # 2. Микро-зум и поворот (после среза 9:16)
    zoom = round(random.uniform(0.93, 0.97), 3)  # зум внутрь на 3-7%
    rotate_angle = round(random.uniform(-0.45, 0.45), 2)  # микро-наклон в долях градуса
    
    # 3. Цвет и Гамма
    gamma = round(random.uniform(0.96, 1.04), 3)
    brightness = round(random.uniform(-0.025, 0.025), 3)
    contrast = round(random.uniform(0.97, 1.04), 3)
    saturation = round(random.uniform(0.96, 1.10), 3)
    
    # Микро-сдвиги цветовых каналов (RGB balance)
    cb_r = round(random.uniform(-0.02, 0.02), 3)
    cb_g = round(random.uniform(-0.015, 0.015), 3)
    cb_b = round(random.uniform(-0.02, 0.02), 3)
    
    # Виньетка и шум
    vignette_div = round(random.uniform(9.0, 15.0), 1)
    noise = random.randint(1, 2)
    
    # 4. Аудио Anti-Fingerprint (безопасные частотные микро-сдвиги с защитой разборчивости речи)
    f_bass = random.randint(90, 160)
    g_bass = round(random.uniform(-1.0, 1.0), 2)
    f_treble = random.randint(8500, 11500)
    g_treble = round(random.uniform(-1.2, 1.2), 2)
    
    # 5. Фоновая музыка и энкодинг (деликатная громкость фоновой подложки)
    music_vol = round(random.uniform(0.020, 0.035), 3)
    music_offset = round(random.uniform(0.0, 30.0), 1)
    audio_bitrate = random.choice(["192k", "208k", "224k"])
    crf = random.randint(21, 24)
    
    return {
        'speed': speed,
        'zoom': zoom,
        'rotate_angle': rotate_angle,
        'gamma': gamma,
        'brightness': brightness,
        'contrast': contrast,
        'saturation': saturation,
        'cb_r': cb_r,
        'cb_g': cb_g,
        'cb_b': cb_b,
        'vignette_div': vignette_div,
        'noise': noise,
        'f_bass': f_bass,
        'g_bass': g_bass,
        'f_treble': f_treble,
        'g_treble': g_treble,
        'music_vol': music_vol,
        'music_offset': music_offset,
        'audio_bitrate': audio_bitrate,
        'crf': crf
    }


def process_video_v2(
    series_path,
    avatar_path,
    output_dir="output",
    chroma_intensity=25,       # Интенсивность удаления фона (по умолчанию 25% — чистый контур без полупрозрачности)
    chroma_color="0x00FF00",   # Ключевой цвет (0x00FF00)
    chroma_despill=False,      # Деспилл ореола
    avatar_scale_pct=42,       # Размер аватара по ширине (% от 1080px, по умолчанию 42% ~ 454px, высота ~806px)
    avatar_position="center",  # "center", "right", "left"
    avatar_bottom_offset=0,    # Отступ снизу в пикселях
    avatar_audio_enabled=False,# Звук аватара намеренно исключен (аватар накладывается только визуально)
    avatar_volume=0.0,
    uniqualize_video=True,     # Вся глубокая уникализация видео
    uniqualize_audio=True,     # Вся анти-детект обработка звука
    enable_music=True,         # Подмешивание фоновой музыки
    use_gpu=True,              # Использовать NVENC GPU если доступно
    trim_start=None,           # Начало фрагмента (секунды или None)
    trim_end=None,             # Конец фрагмента (секунды или None)
    use_layered_mode=True,     # Режим 3 слоёв (Вариант А: размытый фон + окно 205/492px + аватар)
    layer_top_offset=205,      # Отступ сверху в px
    layer_bottom_offset=492,   # Отступ снизу в px
    banner_path=None,          # Путь к файлу баннера (например "bannerNatria/NATRIA_VPN.mp4")
    banner_speed=1.3,          # Ускорение баннера (по правилу 3.6 до 1.3x)
    banner_chroma_color="0x00FF00", # Цвет хромакея баннера
    log_callback=print
):
    """
    Основной процессор UniqualizerV2:
    1. Режим 3 слоёв (Вариант А) или стандартный срез 9:16 (1080x1920).
    2. Применяет всестороннюю уникализацию без черных полос (поворот с авто-компенсацией).
    3. Вырезает зеленый фон аватара в 100% прозрачность через colorkey (CapCut 50% стиль).
    4. Строго синхронизирует таймкоды видео и звука с нулевой задержкой (anti-desync).
    5. Кодирует совместимый MP4 (High 4.1 + yuv420p + faststart) для воспроизведения на всех плеерах.
    """
    if not check_ffmpeg():
        log_callback("ОШИБКА: FFmpeg не найден в системе!")
        return False, None

    if not os.path.exists(series_path):
        log_callback(f"ОШИБКА: Видео сериала не найдено: {series_path}")
        return False, None

    if not os.path.exists(avatar_path):
        log_callback(f"ОШИБКА: Видео аватара не найдено: {avatar_path}")
        return False, None

    if not os.path.exists(output_dir):
        os.makedirs(output_dir, exist_ok=True)

    series_info = get_media_info(series_path)
    avatar_info = get_media_info(avatar_path)

    if not series_info or not series_info["has_video"]:
        log_callback("ОШИБКА: Файл сериала не содержит корректного видеопотока!")
        return False, None

    if not avatar_info or not avatar_info["has_video"]:
        log_callback("ОШИБКА: Файл аватара не содержит корректного видеопотока!")
        return False, None

    out_filename = f"uniqV2_{generate_random_string()}_{datetime.now().strftime('%H%M%S')}.mp4"
    output_path = os.path.join(output_dir, out_filename)

    params = get_random_uniqualize_params()

    # Геометрия окна 3-слойного режима
    top_off = max(0, int(layer_top_offset))
    bot_off = max(0, int(layer_bottom_offset))
    window_h = max(200, 1920 - top_off - bot_off)
    window_w = 1080

    # Очистка формата цвета хромакея
    key_col = str(chroma_color).strip().replace('#', '0x')
    if not key_col.startswith('0x'):
        key_col = '0x' + key_col

    # Расчет параметров удаления фона под стиль CapCut (с защитой от полупрозрачности тела)
    norm_intensity = max(0.01, min(1.0, float(chroma_intensity) / 100.0))
    colorkey_sim = 0.05 + (norm_intensity * 0.15)     # при 50% -> 0.125 (чисто срезает фон, тело 100% плотное)
    colorkey_blend = 0.01 + (norm_intensity * 0.04)   # при 50% -> 0.03 (деликатное сглаживание)

    # Размер аватара по ширине
    target_avatar_w = int(1080 * (avatar_scale_pct / 100.0))
    target_avatar_w = (target_avatar_w // 2) * 2
    if target_avatar_w < 200:
        target_avatar_w = 200

    # Позиция оверлея аватара внизу экрана
    b_off = max(0, int(avatar_bottom_offset))
    if avatar_position == "right":
        overlay_x = "W-w-30"
    elif avatar_position == "left":
        overlay_x = "30"
    else:  # "center"
        overlay_x = "(W-w)/2"
    overlay_y = f"H-h-{b_off}" if b_off > 0 else "H-h"

    # ==================== ПОСТРОЕНИЕ ВИДЕО ФИЛЬТРОВ ====================
    v_pts_expr = "PTS-STARTPTS"

    if use_layered_mode:
        # Режим 3 слоёв (Вариант А):
        # Слой 1 (Задник): Размытое вертикальное видео сериала (9:16) с мягким затемнением
        layer1_filter = (
            f"[v_raw_bg]crop='min(iw,trunc(ih*9/16/2)*2)':'min(ih,trunc(iw*16/9/2)*2)':'(iw-ow)/2':'(ih-oh)/2',"
            f"scale=1080:1920:flags=lanczos,"
            f"boxblur=25:5,"
            f"eq=brightness=-0.08:contrast=0.92,"
            f"setsar=1[v_layer1];"
        )
        # Слой 2 (Основное окно): Центровой срез под пропорцию окна (1080:window_h) - Вариант А
        crop_w_expr = f"'min(iw,trunc(ih*{window_w}/{window_h}/2)*2)'"
        crop_h_expr = f"'min(ih,trunc(iw*{window_h}/{window_w}/2)*2)'"
        layer2_crop = f"crop={crop_w_expr}:{crop_h_expr}:'(iw-ow)/2':'(ih-oh)/2'"

        if uniqualize_video:
            sc_w = int(window_w * 1.04)
            sc_h = int(window_h * 1.04)
            layer2_filter = (
                f"[v_raw_main]{layer2_crop},"
                f"scale={sc_w}:{sc_h}:flags=lanczos,"
                f"rotate={params['rotate_angle']}*PI/180:ow={sc_w}:oh={sc_h}:c=black,"
                f"crop={window_w}:{window_h}:(iw-{window_w})/2:(ih-{window_h})/2,"
                f"crop=w='trunc(iw*{params['zoom']}/2)*2':h='trunc(ih*{params['zoom']}/2)*2':x='(iw-ow)/2':y='(ih-oh)/2',"
                f"scale={window_w}:{window_h},"
                f"eq=gamma={params['gamma']}:brightness={params['brightness']}:contrast={params['contrast']}:saturation={params['saturation']},"
                f"colorbalance=rs={params['cb_r']}:gs={params['cb_g']}:bs={params['cb_b']},"
                f"unsharp=3:3:0.4:3:3:0.2,"
                f"setsar=1[v_layer2];"
            )
        else:
            layer2_filter = (
                f"[v_raw_main]{layer2_crop},"
                f"scale={window_w}:{window_h}:flags=lanczos,setsar=1[v_layer2];"
            )

        main_video_filter = (
            f"[0:v]setpts={v_pts_expr},split=2[v_raw_bg][v_raw_main];"
            f"{layer1_filter}"
            f"{layer2_filter}"
            f"[v_layer1][v_layer2]overlay=0:{top_off}:format=yuv420[v_comp1];"
        )
        base_video_tag = "[v_comp1]"
    else:
        # Стандартный полноэкранный 9:16 срез (1080x1920)
        center_crop_filter = (
            "crop='min(iw,trunc(ih*9/16/2)*2)':'min(ih,trunc(iw*16/9/2)*2)':'(iw-ow)/2':'(ih-oh)/2'"
        )
        if uniqualize_video:
            bg_uniqualize = (
                f",scale=1120:1990:flags=lanczos,"
                f"rotate={params['rotate_angle']}*PI/180:ow=1120:oh=1990:c=black,"
                f"crop=1080:1920:(iw-1080)/2:(ih-1920)/2,"
                f"crop=w='trunc(iw*{params['zoom']}/2)*2':h='trunc(ih*{params['zoom']}/2)*2':x='(iw-ow)/2':y='(ih-oh)/2',"
                f"scale=1080:1920,"
                f"eq=gamma={params['gamma']}:brightness={params['brightness']}:contrast={params['contrast']}:saturation={params['saturation']},"
                f"colorbalance=rs={params['cb_r']}:gs={params['cb_g']}:bs={params['cb_b']},"
                f"vignette=PI/{params['vignette_div']:.1f},"
                f"unsharp=3:3:0.4:3:3:0.2,"
                f"setsar=1"
            )
        else:
            bg_uniqualize = ",scale=1080:1920:flags=lanczos,setsar=1"
        main_video_filter = f"[0:v]setpts={v_pts_expr},{center_crop_filter}{bg_uniqualize}[v_bg];"
        base_video_tag = "[v_bg]"

    # 2. Слой 3: Видео ИИ Аватара (удаление зеленого фона)
    despill_str = ",despill=type=green:mix=0.30:expand=0.0" if chroma_despill else ""
    avatar_video_filter = (
        f"[1:v]setpts=PTS-STARTPTS,"
        f"colorkey=color={key_col}:similarity={colorkey_sim:.3f}:blend={colorkey_blend:.3f}"
        f"{despill_str},"
        f"scale={target_avatar_w}:-2:flags=lanczos,"
        f"format=yuva420p[v_avatar];"
    )

    # 3. Наложение аватара поверх композиции:
    # Важно: format=yuv420 в overlay гарантирует чистый вывод без альфа-канала для максимальной совместимости плееров
    orig_fps = series_info.get("fps", 30)
    final_fps = 60 if orig_fps >= 45 else 30
    noise_str = f",noise=alls={params['noise']}:allf=t+u" if uniqualize_video else ""

    composite_filter = (
        f"{base_video_tag}[v_avatar]overlay={overlay_x}:{overlay_y}:format=yuv420:shortest=1"
        f"{noise_str},"
        f"fps={final_fps},"
        f"setsar=1[v_comp_base];"
    )

    # ==================== ОПРЕДЕЛЕНИЕ ПАРАМЕТРОВ БАННЕРА ====================
    series_dur = series_info.get("duration", 60.0) or 60.0
    if trim_start is not None and trim_start > 0 and trim_end is not None and trim_end > 0:
        frag_dur = max(1.0, trim_end - trim_start)
    elif trim_end is not None and trim_end > 0:
        frag_dur = max(1.0, trim_end)
    elif trim_start is not None and trim_start > 0:
        frag_dur = max(1.0, series_dur - trim_start)
    else:
        frag_dur = series_dur

    has_banner = False
    banner_info = None
    effective_banner_dur = 0.0
    b_speed = max(0.5, min(1.3, float(banner_speed))) if banner_speed else 1.3

    if banner_path and os.path.exists(banner_path):
        b_info = get_media_info(banner_path)
        if b_info and b_info.get("has_video", False):
            has_banner = True
            banner_info = b_info
            raw_b_dur = banner_info.get("duration", 7.2) or 7.2
            effective_banner_dur = raw_b_dur / b_speed
        else:
            log_callback(f"⚠️ Предупреждение: Файл баннера поврежден или не содержит видео: {banner_path}")

    # Распределение индексов входов FFmpeg: 0 = сериал, 1 = аватар
    bg_music_file = get_background_music() if enable_music else None
    next_input_idx = 2
    if bg_music_file:
        bg_input_idx = next_input_idx
        next_input_idx += 1

    if has_banner:
        banner_input_idx = next_input_idx
        next_input_idx += 1

    # Правила размещения баннера (3.1 & 3.4):
    # До 2:00 (120с) — 1 баннер строго по середине ролика (t = frag_dur / 2).
    # От 2:00 минут (120с) — 2 баннера: на 0:30 (30с) и 1:30 (90с).
    if has_banner:
        if frag_dur < 120.0:
            banner_timestamps = [round(frag_dur / 2.0, 2)]
        else:
            banner_timestamps = [30.0, 90.0]

    # ==================== ПОСТРОЕНИЕ АУДИО ФИЛЬТРОВ ====================
    audio_inputs_to_mix = []
    audio_filters_list = []

    has_series_audio = series_info["has_audio"]
    if has_series_audio:
        if uniqualize_audio:
            # 1. Идеальный липсинк 1:1 (asetpts=PTS-STARTPTS, без смещения фаз и рассинхрона)
            # 2. aformat гарантирует чистый stereo layout (защита от моно-исходников)
            # 3. Полное сохранение оригинального тембра и высоты голоса актеров (без пищания и роботов)
            # 4. Очистка неслышимых инфранизов и ультразвука (highpass=35, lowpass=18000)
            series_audio_fx = (
                "[0:a]asetpts=PTS-STARTPTS,"
                "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                "highpass=f=35,lowpass=f=18000,"
                "volume=1.0[a_series];"
            )
        else:
            series_audio_fx = (
                "[0:a]asetpts=PTS-STARTPTS,"
                "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                "volume=1.0[a_series];"
            )
        audio_filters_list.append(series_audio_fx)
        audio_inputs_to_mix.append("[a_series]")
    else:
        audio_filters_list.append("aevalsrc=0:channel_layout=stereo:sample_rate=44100[a_series];")
        audio_inputs_to_mix.append("[a_series]")

    # Звук аватара намеренно исключен: аватар используется исключительно как визуальный оверлей реакции
    include_avatar_audio = avatar_audio_enabled and avatar_info.get("has_audio", False) and avatar_volume > 0
    if include_avatar_audio:
        av_vol = max(0.0, float(avatar_volume))
        avatar_audio_fx = (
            f"[1:a]asetpts=PTS-STARTPTS,"
            f"asetrate=44100*{params['speed']:.4f},"
            f"aresample=44100:async=1:first_pts=0,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"volume={av_vol:.2f}[a_avatar];"
        )
        audio_filters_list.append(avatar_audio_fx)
        audio_inputs_to_mix.append("[a_avatar]")

    # Фоновая музыка
    if bg_music_file:
        bg_audio_fx = (
            f"[{bg_input_idx}:a]asetpts=PTS-STARTPTS,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"volume={params['music_vol']:.3f}[a_bg];"
        )
        audio_filters_list.append(bg_audio_fx)
        audio_inputs_to_mix.append("[a_bg]")

    # Сведение аудио:
    # normalize=0 сохраняет 100% громкость фильма (не делит на N),
    # а alimiter защищает от цифрового клиппинга и искажений.
    if len(audio_inputs_to_mix) > 1:
        mix_str = (
            "".join(audio_inputs_to_mix) +
            f"amix=inputs={len(audio_inputs_to_mix)}:normalize=0:duration=first:dropout_transition=2,"
            f"alimiter=limit=0.98:attack=5:release=50[a_comp_base];"
        )
        audio_filters_list.append(mix_str)
    else:
        single_in = audio_inputs_to_mix[0]
        audio_filters_list.append(f"{single_in}alimiter=limit=0.98:attack=5:release=50[a_comp_base];")

    # ==================== СТОП-КАДР И ИНТЕГРАЦИЯ БАННЕРА ====================
    if not has_banner:
        banner_filter = (
            "[v_comp_base]null[vout];"
            "[a_comp_base]anull[aout]"
        )
    else:
        b_key_col = str(banner_chroma_color).strip().replace('#', '0x')
        if not b_key_col.startswith('0x'):
            b_key_col = '0x' + b_key_col

        loop_fr = int(effective_banner_dur * final_fps) + 30

        # Баннер масштабируется до 1080x490 (529 200 px² = 25.52% площади экрана > 25% по правилу 3.2),
        # строго по центру экрана ((W-w)/2 : (H-h)/2).
        # Хромакей вырезается через colorkey и despill для идеальных краев без зеленых ореолов.
        banner_v_base = (
            f"[{banner_input_idx}:v]setpts=PTS/{b_speed:.4f},"
            f"colorkey=color={b_key_col}:similarity=0.25:blend=0.05,"
            f"despill=type=green:mix=0.5,"
            f"scale=1080:490:flags=lanczos,"
            f"setsar=1,fps={final_fps}"
        )

        # Озвучка баннера: ускорение atempo, громкость +40% (volume=1.4) + alimiter для 100% разборчивости (правило 3.5)
        if banner_info.get("has_audio", False):
            banner_a_base = (
                f"[{banner_input_idx}:a]atempo={b_speed:.4f},"
                f"volume=1.4,"
                f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                f"alimiter=limit=0.98:attack=5:release=50"
            )
        else:
            banner_a_base = f"aevalsrc=0:channel_layout=stereo:sample_rate=44100:d={effective_banner_dur:.2f}"

        if len(banner_timestamps) == 1:
            t1 = banner_timestamps[0]
            banner_filter = (
                f"{banner_v_base}[v_ban_k];"
                f"{banner_a_base}[a_ban];"
                f"[v_comp_base]split=3[v_raw1][v_raw_frz][v_raw2];"
                f"[v_raw1]trim=0:{t1},setpts=PTS-STARTPTS,setsar=1,fps={final_fps}[v_part1];"
                f"[v_raw_frz]trim={t1}:{t1+0.04:.2f},setpts=PTS-STARTPTS,loop=loop={loop_fr}:size=1:start=0,setsar=1,fps={final_fps}[v_frz];"
                f"[v_frz][v_ban_k]overlay=(W-w)/2:(H-h)/2:shortest=1:format=yuv420,fps={final_fps},setsar=1[v_ban_seg];"
                f"[v_raw2]trim=start={t1},setpts=PTS-STARTPTS,setsar=1,fps={final_fps}[v_part2];"
                f"[a_comp_base]asplit=2[a_raw1][a_raw2];"
                f"[a_raw1]atrim=0:{t1},asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a_part1];"
                f"[a_raw2]atrim=start={t1},asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a_part2];"
                f"[v_part1][a_part1][v_ban_seg][a_ban][v_part2][a_part2]concat=n=3:v=1:a=1[vout][aout]"
            )
        else:
            t1 = banner_timestamps[0]
            t2 = banner_timestamps[1]
            banner_filter = (
                f"{banner_v_base},split=2[v_ban_k1][v_ban_k2];"
                f"{banner_a_base},asplit=2[a_ban1][a_ban2];"
                f"[v_comp_base]split=5[v_raw1][v_rf1][v_raw2][v_rf2][v_raw3];"
                f"[v_raw1]trim=0:{t1},setpts=PTS-STARTPTS,setsar=1,fps={final_fps}[v_part1];"
                f"[v_rf1]trim={t1}:{t1+0.04:.2f},setpts=PTS-STARTPTS,loop=loop={loop_fr}:size=1:start=0,setsar=1,fps={final_fps}[v_frz1];"
                f"[v_frz1][v_ban_k1]overlay=(W-w)/2:(H-h)/2:shortest=1:format=yuv420,fps={final_fps},setsar=1[v_ban_seg1];"
                f"[v_raw2]trim={t1}:{t2},setpts=PTS-STARTPTS,setsar=1,fps={final_fps}[v_part2];"
                f"[v_rf2]trim={t2}:{t2+0.04:.2f},setpts=PTS-STARTPTS,loop=loop={loop_fr}:size=1:start=0,setsar=1,fps={final_fps}[v_frz2];"
                f"[v_frz2][v_ban_k2]overlay=(W-w)/2:(H-h)/2:shortest=1:format=yuv420,fps={final_fps},setsar=1[v_ban_seg2];"
                f"[v_raw3]trim=start={t2},setpts=PTS-STARTPTS,setsar=1,fps={final_fps}[v_part3];"
                f"[a_comp_base]asplit=3[a_raw1][a_raw2][a_raw3];"
                f"[a_raw1]atrim=0:{t1},asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a_part1];"
                f"[a_raw2]atrim={t1}:{t2},asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a_part2];"
                f"[a_raw3]atrim=start={t2},asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a_part3];"
                f"[v_part1][a_part1][v_ban_seg1][a_ban1][v_part2][a_part2][v_ban_seg2][a_ban2][v_part3][a_part3]concat=n=5:v=1:a=1[vout][aout]"
            )

    full_filter_complex = (
        main_video_filter +
        avatar_video_filter +
        composite_filter +
        "".join(audio_filters_list) +
        banner_filter
    )

    # Сборка команды FFmpeg
    cmd = ["ffmpeg", "-y"]

    # Обрезка времени с -avoid_negative_ts make_zero
    has_trim = (trim_start is not None and trim_start > 0) or (trim_end is not None and trim_end > 0)
    if trim_start is not None and trim_start > 0:
        cmd.extend(["-ss", str(trim_start)])
    if trim_end is not None and trim_end > 0:
        cmd.extend(["-to", str(trim_end)])
    if has_trim:
        cmd.extend(["-avoid_negative_ts", "make_zero"])

    cmd.extend(["-i", series_path])

    # Вход 1: Аватар зацикливается бесконечно (-stream_loop -1)
    cmd.extend(["-stream_loop", "-1", "-i", avatar_path])

    # Вход 2: Фоновая музыка
    if bg_music_file:
        cmd.extend(["-ss", str(params['music_offset']), "-stream_loop", "-1", "-i", bg_music_file])

    # Вход 3: Баннер
    if has_banner:
        cmd.extend(["-i", banner_path])

    # Выбор энкодера с профилем High 4.1 для максимальной совместимости всех плееров
    gpu_active = use_gpu and HAS_NVENC
    if gpu_active:
        enc_args = [
            "-c:v", "h264_nvenc",
            "-preset", "p4",
            "-cq", str(params['crf']),
            "-profile:v", "high",
            "-level", "4.1"
        ]
    else:
        enc_args = [
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", str(params['crf']),
            "-profile:v", "high",
            "-level", "4.1"
        ]

    cmd.extend([
        "-filter_complex", full_filter_complex,
        "-map", "[vout]",
        "-map", "[aout]",
        "-pix_fmt", "yuv420p",
        "-r", str(final_fps)
    ])
    cmd.extend(enc_args)
    cmd.extend([
        "-c:a", "aac",
        "-b:a", params['audio_bitrate'],
        "-ar", "44100",
        "-ac", "2",
        "-movflags", "+faststart",   # Перемещает индекс moov в начало: мгновенный старт на всех плеерах и в вебе
        "-shortest",
        "-map_metadata", "-1",
        output_path
    ])

    log_callback("=" * 60)
    log_callback("🚀 СТАРТ УНИКАЛИЗАТОРА V2 (9:16 + ИИ РЕАКЦИЯ)")
    log_callback("=" * 60)
    encoder_name = "NVIDIA NVENC (GPU Ускорение)" if gpu_active else "libx264 (CPU Процессор)"
    log_callback(f"Энкодер: {encoder_name} | Профиль: High 4.1 (100% совместимость)")
    log_callback(f"Формат: 9:16 (1080x1920) | FPS: {final_fps} | faststart: ВКЛ")
    if use_layered_mode:
        log_callback(f"Компоновка: 3-Слойный режим (Вариант А) | Отступы: верх={top_off}px, низ={bot_off}px | Окно: 1080x{window_h}px")
    else:
        log_callback("Компоновка: Обычный режим (полноэкранный срез 9:16)")
    
    if trim_start is not None or trim_end is not None:
        t_s = format_seconds_to_hms(trim_start or 0)
        t_e = format_seconds_to_hms(trim_end) if trim_end else "конец"
        log_callback(f"Нарезка фрагмента: с {t_s} по {t_e} (синхронизация аудио-видео активна)")

    log_callback(f"Хромакей аватара: Интенсивность {chroma_intensity}% (CapCut) | Чистая прозрачность (colorkey)")
    log_callback(f"Позиция аватара: {avatar_position.upper()} | Ширина: {target_avatar_w}px ({avatar_scale_pct}%)")
    if include_avatar_audio:
        log_callback(f"Звук аватара: ВКЛ (Громкость {int(avatar_volume * 100)}%)")
    else:
        log_callback("Звук аватара: ИСКЛЮЧЕН (аватар накладывается без звука)")
    if uniqualize_video:
        log_callback(f"Анти-детект видео: Зум x{1/params['zoom']:.2f} | Поворот {params['rotate_angle']:+.2f}° (без черных полос) | Гамма {params['gamma']}")
    if uniqualize_audio:
        log_callback("Анти-детект аудио: Липсинк 1:1 (естественный тембр голоса) | Частотная очистка (<35Hz, >18kHz)")
    if bg_music_file:
        log_callback(f"Фоновая музыка: {os.path.basename(bg_music_file)} (громкость {int(params['music_vol']*100)}%)")
    if has_banner:
        if len(banner_timestamps) == 1:
            log_callback(f"📢 Рекламный баннер: 1 показ строго в середине ({banner_timestamps[0]}с) | Длина: {effective_banner_dur:.1f}с | Стоп-кадр: ВКЛ")
        else:
            log_callback(f"📢 Рекламный баннер: 2 показа (на 0:30 и 1:30) | Длина: {effective_banner_dur:.1f}с | Стоп-кадр: ВКЛ")
        log_callback(f"   Размер: 1080x490 (25.5% экрана >= 25%, центр) | Ускорение баннера: {b_speed}x (правило 3.6)")
        log_callback("   Озвучка баннера: громкая и четкая (+40%) | Основное видео и музыка на паузе во время баннера")
    else:
        log_callback("Рекламный баннер: НЕ ИСПОЛЬЗУЕТСЯ")
    log_callback("Идет рендеринг, пожалуйста подождите...")

    start_time = time.time()
    try:
        startupinfo = None
        if os.name == 'nt':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            startupinfo=startupinfo
        )
        _, stderr = process.communicate()
        elapsed = round(time.time() - start_time, 1)

        if process.returncode == 0:
            log_callback(f"✅ УСПЕХ! Видео создано за {elapsed} сек.")
            log_callback(f"📁 Сохранено: {output_path}")
            return True, output_path
        else:
            log_callback("❌ ОШИБКА РЕНДЕРИНГА FFmpeg!")
            if stderr:
                err_lines = [l for l in stderr.strip().splitlines() if l.strip()][-8:]
                for el in err_lines:
                    log_callback(f"  {el}")
            return False, None

    except Exception as e:
        log_callback(f"❌ ОШИБКА: {str(e)}")
        return False, None


class TimeMaskEntry(ctk.CTkEntry):
    """
    Поле ввода времени со строгой интерактивной маской ЧЧ:ММ:СС (00:00:00).
    - Автоматически форматирует вводимые цифры под маску ЧЧ:ММ:СС;
    - Фильтрует нечисловой ввод;
    - При потере фокуса дополняет нулями и валидирует диапазоны (минуты <= 59, секунды <= 59);
    - Поддерживает получение и установку времени в секундах.
    """
    def __init__(self, master=None, default="00:00:00", on_change=None, **kwargs):
        if "font" not in kwargs:
            kwargs["font"] = ctk.CTkFont(family="Consolas", size=14, weight="bold")
        super().__init__(master, **kwargs)
        self.on_change = on_change
        self.insert(0, default)
        self.bind("<KeyRelease>", self._on_key_release)
        self.bind("<FocusOut>", self._on_focus_out)

    def _on_key_release(self, event):
        if event.keysym in ("Left", "Right", "Up", "Down", "Tab", "Shift_L", "Shift_R", "Home", "End"):
            if self.on_change:
                self.on_change()
            return

        cur = self.get()
        cursor_pos = self._entry.index("insert")
        text_before = cur[:cursor_pos]
        digits_before = sum(1 for c in text_before if c.isdigit())

        # Оставляем только цифры, максимум 6 штук (ЧЧММСС)
        digits = "".join(c for c in cur if c.isdigit())[:6]

        # Накладываем маску ЧЧ:ММ:СС
        formatted = ""
        for i, d in enumerate(digits):
            if i in (2, 4):
                formatted += ":"
            formatted += d

        if formatted != cur:
            self.delete(0, "end")
            self.insert(0, formatted)
            
            # Корректно восстанавливаем положение курсора
            new_cursor = 0
            counted = 0
            for i, c in enumerate(formatted):
                if c.isdigit():
                    counted += 1
                if counted == digits_before:
                    new_cursor = i + 1
                    break
            else:
                new_cursor = len(formatted)
            self._entry.icursor(new_cursor)

        if self.on_change:
            self.on_change()

    def _on_focus_out(self, event=None):
        cur = self.get().strip()
        digits = "".join(c for c in cur if c.isdigit())
        if not digits:
            formatted = "00:00:00"
        elif len(digits) <= 2:
            formatted = f"00:00:{int(digits):02d}"
        elif len(digits) <= 4:
            m = min(59, int(digits[:-2]))
            s = min(59, int(digits[-2:]))
            formatted = f"00:{m:02d}:{s:02d}"
        else:
            h = int(digits[:2])
            m = min(59, int(digits[2:4]))
            s = min(59, int(digits[4:6]))
            formatted = f"{h:02d}:{m:02d}:{s:02d}"

        self.delete(0, "end")
        self.insert(0, formatted)
        if self.on_change:
            self.on_change()

    def set_time(self, time_str):
        self.delete(0, "end")
        self.insert(0, str(time_str))
        self._on_focus_out()

    def set_seconds(self, sec):
        sec = max(0.0, float(sec))
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = int(sec % 60)
        self.delete(0, "end")
        self.insert(0, f"{h:02d}:{m:02d}:{s:02d}")
        if self.on_change:
            self.on_change()

    def get_seconds(self):
        cur = self.get().strip()
        digits = "".join(c for c in cur if c.isdigit())
        if not digits:
            return 0.0
        if len(digits) <= 2:
            return float(digits)
        elif len(digits) <= 4:
            m = int(digits[:-2])
            s = int(digits[-2:])
            return float(m * 60 + s)
        else:
            h = int(digits[:-4])
            m = int(digits[-4:-2])
            s = int(digits[-2:])
            return float(h * 3600 + m * 60 + s)


class AppV2(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Видео Уникализатор V2 — 9:16 + ИИ Реакция PRO")
        self.geometry("740x870")
        self.minsize(700, 780)

        # Переменные путей и состояния
        self.series_path = ctk.StringVar()
        self.avatar_path = ctk.StringVar()
        self.banner_path = ctk.StringVar()
        self.series_duration = 0.0

        # Авто-обнаружение стандартного баннера в папке bannerNatria
        default_banner = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bannerNatria", "NATRIA_VPN.mp4")
        if not os.path.exists(default_banner):
            default_banner = os.path.join("bannerNatria", "NATRIA_VPN.mp4")
        if os.path.exists(default_banner):
            self.banner_path.set(os.path.abspath(default_banner))

        # Создаем необходимые директории по умолчанию
        for d in ["output", "topVideo", "underVideo", "avatarVideo", "bg_music", "bannerNatria"]:
            os.makedirs(d, exist_ok=True)

        self._build_ui()

    def _build_ui(self):
        # Верхняя плашка заголовка
        self.header_frame = ctk.CTkFrame(self, corner_radius=0, fg_color="#1a1a24")
        self.header_frame.pack(fill="x", padx=0, pady=0)

        self.title_label = ctk.CTkLabel(
            self.header_frame,
            text="🎬 УНИКАЛИЗАТОР V2 (9:16 + ИИ АВАТАР)",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color="#ffffff"
        )
        self.title_label.pack(pady=(12, 2))

        self.sub_label = ctk.CTkLabel(
            self.header_frame,
            text="Авто-перемонтаж 16:9 в 9:16 из центра • CapCut 50% GreenScreen • Глубокий Анти-Детект",
            font=ctk.CTkFont(size=12),
            text_color="#8da4c4"
        )
        self.sub_label.pack(pady=(0, 10))

        # Основной скроллируемый контейнер для комфортной работы на любых экранах
        self.scroll_container = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.scroll_container.pack(fill="both", expand=True, padx=16, pady=8)

        # ----------------- КАРТОЧКА 1: ОСНОВНОЙ СЕРИАЛ (16:9) -----------------
        self.card_series = ctk.CTkFrame(self.scroll_container, corner_radius=12)
        self.card_series.pack(fill="x", pady=6)

        header_s = ctk.CTkFrame(self.card_series, fg_color="transparent")
        header_s.pack(fill="x", padx=14, pady=(10, 2))
        ctk.CTkLabel(
            header_s,
            text="1. Исходное видео сериала / фильма (16:9)",
            font=ctk.CTkFont(size=14, weight="bold")
        ).pack(side="left")
        ctk.CTkLabel(
            header_s,
            text="[Центральный кроп в 9:16]",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#3b8ed0"
        ).pack(side="right")

        row_s = ctk.CTkFrame(self.card_series, fg_color="transparent")
        row_s.pack(fill="x", padx=14, pady=6)
        self.entry_series = ctk.CTkEntry(
            row_s,
            textvariable=self.series_path,
            placeholder_text="Выберите горизонтальное видео сериала (16:9)...",
            state="readonly"
        )
        self.entry_series.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.btn_series = ctk.CTkButton(
            row_s,
            text="Выбрать",
            width=100,
            command=lambda: self.select_file(self.series_path, "topVideo", self.lbl_series_info)
        )
        self.btn_series.pack(side="right")

        # Информация о файле сериала
        self.lbl_series_info = ctk.CTkLabel(
            self.card_series,
            text="Файл не выбран. Поддерживаются .mp4, .mov, .mkv, .avi",
            font=ctk.CTkFont(size=11),
            text_color="#888888"
        )
        self.lbl_series_info.pack(anchor="w", padx=14, pady=(0, 6))

        # ----------------- БЛОК ОБРЕЗКИ / НАЧАЛО И КОНЕЦ (С МАСКОЙ) -----------------
        self.frame_trim = ctk.CTkFrame(self.card_series, corner_radius=10, fg_color="#181824", border_width=1, border_color="#2b2b3d")
        self.frame_trim.pack(fill="x", padx=14, pady=(4, 12))

        # Заголовок блока нарезки
        trim_header = ctk.CTkFrame(self.frame_trim, fg_color="transparent")
        trim_header.pack(fill="x", padx=12, pady=(8, 4))

        ctk.CTkLabel(
            trim_header,
            text="✂️ Фрагмент нарезки сериала (Откуда и До куда):",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#ffffff"
        ).pack(side="left")

        ctk.CTkLabel(
            trim_header,
            text="Маска ввода: ЧЧ:ММ:СС",
            font=ctk.CTkFont(size=11, slant="italic"),
            text_color="#8da4c4"
        ).pack(side="right")

        # Сетка ввода времени: НАЧАЛО (ОТ) и КОНЕЦ (ДО)
        time_grid = ctk.CTkFrame(self.frame_trim, fg_color="transparent")
        time_grid.pack(fill="x", padx=12, pady=4)

        # 1. Колонка НАЧАЛО (ОТ)
        col_start = ctk.CTkFrame(time_grid, fg_color="transparent")
        col_start.pack(side="left", fill="x", expand=True, padx=(0, 8))

        ctk.CTkLabel(
            col_start,
            text="Начало (ОТ):",
            font=ctk.CTkFont(size=12, weight="bold")
        ).pack(anchor="w", pady=(0, 2))

        row_start_input = ctk.CTkFrame(col_start, fg_color="transparent")
        row_start_input.pack(fill="x")

        self.entry_start = TimeMaskEntry(
            row_start_input,
            default="00:00:00",
            on_change=self._update_trim_info,
            width=130,
            justify="center"
        )
        self.entry_start.pack(side="left", padx=(0, 6))

        self.btn_start_zero = ctk.CTkButton(
            row_start_input,
            text="⏮️ С начала",
            width=90,
            height=28,
            fg_color="#2c3240",
            hover_color="#3b4356",
            command=lambda: self.entry_start.set_seconds(0)
        )
        self.btn_start_zero.pack(side="left")

        # 2. Колонка КОНЕЦ (ДО)
        col_end = ctk.CTkFrame(time_grid, fg_color="transparent")
        col_end.pack(side="right", fill="x", expand=True, padx=(8, 0))

        ctk.CTkLabel(
            col_end,
            text="Конец (ДО):",
            font=ctk.CTkFont(size=12, weight="bold")
        ).pack(anchor="w", pady=(0, 2))

        row_end_input = ctk.CTkFrame(col_end, fg_color="transparent")
        row_end_input.pack(fill="x")

        self.entry_end = TimeMaskEntry(
            row_end_input,
            default="00:00:00",
            on_change=self._update_trim_info,
            width=130,
            justify="center"
        )
        self.entry_end.pack(side="left", padx=(0, 6))

        self.btn_end_max = ctk.CTkButton(
            row_end_input,
            text="⏭️ До конца",
            width=90,
            height=28,
            fg_color="#2c3240",
            hover_color="#3b4356",
            command=self._set_end_to_video_length
        )
        self.btn_end_max.pack(side="left")

        # 3. Панель быстрых пресетов длительности
        presets_frame = ctk.CTkFrame(self.frame_trim, fg_color="transparent")
        presets_frame.pack(fill="x", padx=12, pady=(6, 4))

        ctk.CTkLabel(
            presets_frame,
            text="Быстрая длина:",
            font=ctk.CTkFont(size=11),
            text_color="#9e9ea8"
        ).pack(side="left", padx=(0, 6))

        btn_opts = [
            ("+30 сек", 30),
            ("+1 мин", 60),
            ("+2 мин", 120),
            ("+3 мин", 180),
        ]
        for label, sec_val in btn_opts:
            ctk.CTkButton(
                presets_frame,
                text=label,
                width=65,
                height=24,
                font=ctk.CTkFont(size=11),
                fg_color="#232733",
                hover_color="#32384a",
                command=lambda s=sec_val: self._add_duration_preset(s)
            ).pack(side="left", padx=2)

        ctk.CTkButton(
            presets_frame,
            text="🔄 Всё видео",
            width=85,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color="#353b4d",
            hover_color="#454d63",
            command=self._reset_trim_to_full
        ).pack(side="left", padx=(6, 0))

        # 4. Информационная плашка длительности и валидации
        self.lbl_trim_status = ctk.CTkLabel(
            self.frame_trim,
            text="⏱ Длительность фрагмента: всё видео целиком",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#00ffcc"
        )
        self.lbl_trim_status.pack(anchor="w", padx=12, pady=(4, 8))

        # ----------------- КАРТОЧКА: РЕЖИМ 3 СЛОЁВ (КОМПОНОВКА КАДРА) -----------------
        self.card_layout = ctk.CTkFrame(self.scroll_container, corner_radius=12)
        self.card_layout.pack(fill="x", pady=6)

        header_l = ctk.CTkFrame(self.card_layout, fg_color="transparent")
        header_l.pack(fill="x", padx=14, pady=(10, 2))
        ctk.CTkLabel(
            header_l,
            text="📐 Компоновка сцены: 3-Слойный режим (Вариант А)",
            font=ctk.CTkFont(size=14, weight="bold")
        ).pack(side="left")

        ctk.CTkLabel(
            header_l,
            text="[Трендовый формат TikTok/Shorts]",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#00e5ff"
        ).pack(side="right")

        row_l_switch = ctk.CTkFrame(self.card_layout, fg_color="transparent")
        row_l_switch.pack(fill="x", padx=14, pady=(4, 6))

        self.layer_mode_var = ctk.BooleanVar(value=True)
        self.switch_layer_mode = ctk.CTkSwitch(
            row_l_switch,
            text="Включить 3-слойный режим (Размытый фон + Окно сериала 205/492px + ИИ Аватар)",
            font=ctk.CTkFont(size=13, weight="bold"),
            variable=self.layer_mode_var,
            command=self._on_layer_mode_toggle
        )
        self.switch_layer_mode.pack(side="left")

        # Панель параметров отступов
        self.frame_offsets = ctk.CTkFrame(self.card_layout, corner_radius=8, fg_color="#181824", border_width=1, border_color="#2b2b3d")
        self.frame_offsets.pack(fill="x", padx=14, pady=(2, 10))

        row_off = ctk.CTkFrame(self.frame_offsets, fg_color="transparent")
        row_off.pack(fill="x", padx=12, pady=(8, 4))

        ctk.CTkLabel(row_off, text="Отступ сверху:", font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=(0, 4))
        self.entry_top_offset = ctk.CTkEntry(row_off, width=60, justify="center")
        self.entry_top_offset.insert(0, "205")
        self.entry_top_offset.pack(side="left", padx=(0, 2))
        ctk.CTkLabel(row_off, text="px", font=ctk.CTkFont(size=11), text_color="#8da4c4").pack(side="left", padx=(0, 16))
        self.entry_top_offset.bind("<KeyRelease>", lambda e: self._update_layer_preview_label())

        ctk.CTkLabel(row_off, text="Отступ снизу:", font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=(0, 4))
        self.entry_bot_offset = ctk.CTkEntry(row_off, width=60, justify="center")
        self.entry_bot_offset.insert(0, "492")
        self.entry_bot_offset.pack(side="left", padx=(0, 2))
        ctk.CTkLabel(row_off, text="px", font=ctk.CTkFont(size=11), text_color="#8da4c4").pack(side="left", padx=(0, 16))
        self.entry_bot_offset.bind("<KeyRelease>", lambda e: self._update_layer_preview_label())

        self.lbl_window_info = ctk.CTkLabel(
            row_off,
            text="Размер окна: 1080 × 1223 px (Вариант А: полное заполнение без полос)",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#00e5ff"
        )
        self.lbl_window_info.pack(side="left")

        # Описание слоёв для полной наглядности
        row_desc = ctk.CTkFrame(self.frame_offsets, fg_color="transparent")
        row_desc.pack(fill="x", padx=12, pady=(0, 8))
        lbl_layers_desc = ctk.CTkLabel(
            row_desc,
            text="• Слой 1 (Задник): Размытое видео сериала 9:16 (blur) • Слой 2 (Центр): Видео 1080×1223 в окне • Слой 3: Аватар поверх",
            font=ctk.CTkFont(size=11),
            text_color="#9da8ba"
        )
        lbl_layers_desc.pack(anchor="w")

        # ----------------- КАРТОЧКА 2: ИИ АВАТАР РЕАКЦИЯ (GREEN SCREEN) -----------------
        self.card_avatar = ctk.CTkFrame(self.scroll_container, corner_radius=12)
        self.card_avatar.pack(fill="x", pady=6)

        header_a = ctk.CTkFrame(self.card_avatar, fg_color="transparent")
        header_a.pack(fill="x", padx=14, pady=(10, 2))
        ctk.CTkLabel(
            header_a,
            text="2. Видео ИИ Аватара (Реакция на Зеленом фоне)",
            font=ctk.CTkFont(size=14, weight="bold")
        ).pack(side="left")
        ctk.CTkLabel(
            header_a,
            text="[Оверлей внизу поверх]",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#28a745"
        ).pack(side="right")

        row_a = ctk.CTkFrame(self.card_avatar, fg_color="transparent")
        row_a.pack(fill="x", padx=14, pady=6)
        self.entry_avatar = ctk.CTkEntry(
            row_a,
            textvariable=self.avatar_path,
            placeholder_text="Выберите видео говорящего аватара на зеленом фоне...",
            state="readonly"
        )
        self.entry_avatar.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.btn_avatar = ctk.CTkButton(
            row_a,
            text="Выбрать",
            width=100,
            command=lambda: self.select_file(self.avatar_path, "avatarVideo", self.lbl_avatar_info)
        )
        self.btn_avatar.pack(side="right")

        self.lbl_avatar_info = ctk.CTkLabel(
            self.card_avatar,
            text="Файл не выбран. Аватар автоматически зацикливается до конца сериала",
            font=ctk.CTkFont(size=11),
            text_color="#888888"
        )
        self.lbl_avatar_info.pack(anchor="w", padx=14, pady=(0, 10))

        # ----------------- КАРТОЧКА 3: НАСТРОЙКИ АВАТАРА (CHROMA KEY & ПОЗИЦИЯ) -----------------
        self.card_settings_av = ctk.CTkFrame(self.scroll_container, corner_radius=12)
        self.card_settings_av.pack(fill="x", pady=6)

        ctk.CTkLabel(
            self.card_settings_av,
            text="⚙️ Настройки Хромакея и Оверлея Аватара",
            font=ctk.CTkFont(size=13, weight="bold")
        ).pack(anchor="w", padx=14, pady=(10, 6))

        # Слайдер интенсивности (CapCut 50%)
        row_chroma = ctk.CTkFrame(self.card_settings_av, fg_color="transparent")
        row_chroma.pack(fill="x", padx=14, pady=(2, 2))
        
        self.lbl_intensity = ctk.CTkLabel(
            row_chroma,
            text="Интенсивность удаления хромакея: 25% (Оптимум: плотное тело без просветов)",
            font=ctk.CTkFont(weight="bold")
        )
        self.lbl_intensity.pack(side="left")

        self.chroma_slider = ctk.CTkSlider(
            self.card_settings_av,
            from_=10,
            to=90,
            number_of_steps=80,
            command=self._on_chroma_change
        )
        self.chroma_slider.set(25)  # По умолчанию 25%
        self.chroma_slider.pack(fill="x", padx=14, pady=(0, 6))

        # Выбор цвета хромакея
        row_color_sel = ctk.CTkFrame(self.card_settings_av, fg_color="transparent")
        row_color_sel.pack(fill="x", padx=14, pady=(2, 6))

        ctk.CTkLabel(row_color_sel, text="Цвет фона:").pack(side="left", padx=(0, 6))
        self.color_choice_var = ctk.StringVar(value="Зеленый (#00FF00)")
        self.combo_color = ctk.CTkOptionMenu(
            row_color_sel,
            values=["Зеленый (#00FF00)", "Студийный зеленый (#54A361)", "Темно-зеленый (#00B140)", "Светло-зеленый (#00FF33)", "Свой HEX"],
            variable=self.color_choice_var,
            width=210,
            command=self._on_color_choice
        )
        self.combo_color.pack(side="left", padx=(0, 10))

        self.entry_hex_color = ctk.CTkEntry(row_color_sel, width=100, placeholder_text="#00FF00")
        self.entry_hex_color.insert(0, "#00FF00")
        self.entry_hex_color.pack(side="left")

        # Переключатели: Despill
        row_switches_av = ctk.CTkFrame(self.card_settings_av, fg_color="transparent")
        row_switches_av.pack(fill="x", padx=14, pady=4)

        self.despill_var = ctk.BooleanVar(value=True)
        self.switch_despill = ctk.CTkSwitch(
            row_switches_av,
            text="Мягкое подавление ореола (Despill)",
            variable=self.despill_var
        )
        self.switch_despill.pack(side="left", padx=(0, 15))

        lbl_no_audio = ctk.CTkLabel(
            row_switches_av,
            text="🔇 Звук аватара исключен (только видеоряд реакции)",
            font=ctk.CTkFont(size=12),
            text_color="#8c93a8"
        )
        lbl_no_audio.pack(side="left")

        # Размер аватара
        row_scale = ctk.CTkFrame(self.card_settings_av, fg_color="transparent")
        row_scale.pack(fill="x", padx=14, pady=(6, 2))
        self.lbl_scale = ctk.CTkLabel(
            row_scale,
            text="Размер аватара (ширина): 42% (~454px, высота ~806px — по умолчанию)",
            font=ctk.CTkFont(weight="bold")
        )
        self.lbl_scale.pack(side="left")

        # Пресеты размера аватара
        row_scale_presets = ctk.CTkFrame(self.card_settings_av, fg_color="transparent")
        row_scale_presets.pack(fill="x", padx=14, pady=(0, 4))
        ctk.CTkLabel(row_scale_presets, text="Пресеты:", font=ctk.CTkFont(size=11), text_color="#8da4c4").pack(side="left", padx=(0, 6))
        for p_txt, p_val in [("42% (По умолчанию)", 42), ("38% (730px)", 38), ("50% (Средний)", 50), ("55% (Крупный)", 55)]:
            ctk.CTkButton(
                row_scale_presets,
                text=p_txt,
                width=115,
                height=22,
                font=ctk.CTkFont(size=11),
                fg_color="#2c3240",
                hover_color="#3b4356",
                command=lambda v=p_val: self._set_avatar_scale(v)
            ).pack(side="left", padx=2)

        self.scale_slider = ctk.CTkSlider(
            self.card_settings_av,
            from_=25,
            to=85,
            number_of_steps=60,
            command=self._on_scale_change
        )
        self.scale_slider.set(42)
        self.scale_slider.pack(fill="x", padx=14, pady=(0, 6))

        # Позиция и отступ снизу
        row_pos = ctk.CTkFrame(self.card_settings_av, fg_color="transparent")
        row_pos.pack(fill="x", padx=14, pady=(4, 10))

        ctk.CTkLabel(row_pos, text="Расположение внизу:").pack(side="left", padx=(0, 6))
        self.pos_segment = ctk.CTkSegmentedButton(
            row_pos,
            values=["По центру", "Справа", "Слева"],
            width=230
        )
        self.pos_segment.set("По центру")
        self.pos_segment.pack(side="left", padx=(0, 15))

        ctk.CTkLabel(row_pos, text="Отступ снизу (px):").pack(side="left", padx=(0, 4))
        self.offset_entry = ctk.CTkEntry(row_pos, width=60)
        self.offset_entry.insert(0, "0")
        self.offset_entry.pack(side="left")

        # ----------------- КАРТОЧКА: АНИМАЦИОННЫЙ ПРОМО-БАННЕР (СТОП-КАДР) -----------------
        self.card_banner = ctk.CTkFrame(self.scroll_container, corner_radius=12)
        self.card_banner.pack(fill="x", pady=6)

        header_b = ctk.CTkFrame(self.card_banner, fg_color="transparent")
        header_b.pack(fill="x", padx=14, pady=(10, 2))
        ctk.CTkLabel(
            header_b,
            text="📢 Анимационный Промо-Баннер (Стоп-Кадр & Озвучка)",
            font=ctk.CTkFont(size=14, weight="bold")
        ).pack(side="left")

        ctk.CTkLabel(
            header_b,
            text="[Правила 3.1 - 3.6]",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#ff9900"
        ).pack(side="right")

        row_b_switch = ctk.CTkFrame(self.card_banner, fg_color="transparent")
        row_b_switch.pack(fill="x", padx=14, pady=(4, 6))

        self.banner_enabled_var = ctk.BooleanVar(value=True)
        self.switch_banner_enable = ctk.CTkSwitch(
            row_b_switch,
            text="Включить анимационный баннер (стоп-кадр видео и музыки на время показа)",
            font=ctk.CTkFont(size=13, weight="bold"),
            variable=self.banner_enabled_var,
            command=self._on_banner_enable_toggle
        )
        self.switch_banner_enable.pack(side="left")

        # Панель параметров баннера
        self.frame_banner_opts = ctk.CTkFrame(self.card_banner, corner_radius=8, fg_color="#181824", border_width=1, border_color="#2b2b3d")
        self.frame_banner_opts.pack(fill="x", padx=14, pady=(2, 10))

        # Выбор файла баннера
        row_b_file = ctk.CTkFrame(self.frame_banner_opts, fg_color="transparent")
        row_b_file.pack(fill="x", padx=12, pady=(8, 4))

        self.entry_banner = ctk.CTkEntry(
            row_b_file,
            textvariable=self.banner_path,
            placeholder_text="Выберите видео рекламного баннера на зеленом фоне (bannerNatria)...",
            state="readonly"
        )
        self.entry_banner.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_banner = ctk.CTkButton(
            row_b_file,
            text="Выбрать",
            width=90,
            command=lambda: self.select_file(self.banner_path, "bannerNatria", self.lbl_banner_info)
        )
        self.btn_banner.pack(side="left", padx=(0, 6))

        self.btn_clear_banner = ctk.CTkButton(
            row_b_file,
            text="Очистить",
            width=80,
            fg_color="#3a3a46",
            hover_color="#4a4a58",
            command=self.clear_banner
        )
        self.btn_clear_banner.pack(side="left")

        # Информационная плашка файла баннера
        self.lbl_banner_info = ctk.CTkLabel(
            self.frame_banner_opts,
            text="Файл не выбран. Баннер будет вырезан от зеленого фона и отцентрирован",
            font=ctk.CTkFont(size=11),
            text_color="#ffcc00" if self.banner_path.get() else "#888888"
        )
        self.lbl_banner_info.pack(anchor="w", padx=12, pady=(0, 6))

        # Блок скорости баннера (Правило 3.6)
        row_b_speed = ctk.CTkFrame(self.frame_banner_opts, fg_color="transparent")
        row_b_speed.pack(fill="x", padx=12, pady=(4, 6))

        self.banner_speed_var = ctk.BooleanVar(value=True)  # По умолчанию 1.3x
        self.switch_banner_speed = ctk.CTkSwitch(
            row_b_speed,
            text="Ускорение баннера 1.3x (по правилу 3.6)",
            font=ctk.CTkFont(size=12, weight="bold"),
            variable=self.banner_speed_var,
            command=self._on_banner_speed_toggle
        )
        self.switch_banner_speed.pack(side="left", padx=(0, 16))

        # Быстрые кнопки пресета скорости
        ctk.CTkButton(
            row_b_speed,
            text="⚡ 1.3x (Пресет)",
            width=100,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color="#2c3240",
            hover_color="#3b4356",
            command=lambda: self._set_banner_speed_mode(True)
        ).pack(side="left", padx=3)

        ctk.CTkButton(
            row_b_speed,
            text="⏱ 1.0x (Оригинал)",
            width=100,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color="#2c3240",
            hover_color="#3b4356",
            command=lambda: self._set_banner_speed_mode(False)
        ).pack(side="left", padx=3)

        # Информационная памятка правил размещения
        row_b_rules = ctk.CTkFrame(self.frame_banner_opts, fg_color="transparent")
        row_b_rules.pack(fill="x", padx=12, pady=(2, 8))

        lbl_rules_text = (
            "• Правила 3.1 & 3.4: Ролик < 2:00 → 1 баннер строго по центру. Ролик ≥ 2:00 → 2 баннера (на 0:30 и 1:30)\n"
            "• Правило 3.2: Размер 1080×490 px (25.5% экрана ≥ 25%), расположен РОВНО по центру\n"
            "• Правило 3.5 & Стоп-Кадр: Озвучка +40% громкости; всё основное видео и звук замирают пока играет баннер"
        )
        ctk.CTkLabel(
            row_b_rules,
            text=lbl_rules_text,
            font=ctk.CTkFont(size=11),
            text_color="#9da8ba",
            justify="left"
        ).pack(anchor="w")

        # ----------------- КАРТОЧКА 4: УНИКАЛИЗАЦИЯ И СИСТЕМА -----------------
        self.card_opts = ctk.CTkFrame(self.scroll_container, corner_radius=12)
        self.card_opts.pack(fill="x", pady=6)

        ctk.CTkLabel(
            self.card_opts,
            text="🛡️ Анти-Детект и Уникализация",
            font=ctk.CTkFont(size=13, weight="bold")
        ).pack(anchor="w", padx=14, pady=(10, 6))

        row_opts1 = ctk.CTkFrame(self.card_opts, fg_color="transparent")
        row_opts1.pack(fill="x", padx=14, pady=3)

        self.uniq_vid_var = ctk.BooleanVar(value=True)
        self.switch_uniq_vid = ctk.CTkSwitch(
            row_opts1,
            text="Видео-эффекты (зум, микро-поворот без черных полос, гамма, виньетка)",
            variable=self.uniq_vid_var
        )
        self.switch_uniq_vid.pack(side="left")

        row_opts2 = ctk.CTkFrame(self.card_opts, fg_color="transparent")
        row_opts2.pack(fill="x", padx=14, pady=3)

        self.uniq_aud_var = ctk.BooleanVar(value=True)
        self.switch_uniq_aud = ctk.CTkSwitch(
            row_opts2,
            text="Аудио-эффекты (липсинк 1:1, естественный тембр, частотная очистка)",
            variable=self.uniq_aud_var
        )
        self.switch_uniq_aud.pack(side="left")

        row_opts3 = ctk.CTkFrame(self.card_opts, fg_color="transparent")
        row_opts3.pack(fill="x", padx=14, pady=(3, 10))

        self.music_var = ctk.BooleanVar(value=True)
        self.switch_music = ctk.CTkSwitch(
            row_opts3,
            text="Фоновая музыка (bg_music)",
            variable=self.music_var
        )
        self.switch_music.pack(side="left", padx=(0, 15))

        self.gpu_var = ctk.BooleanVar(value=HAS_NVENC)
        gpu_txt = "GPU NVENC (Ускорение)" if HAS_NVENC else "GPU (Недоступно, CPU x264)"
        self.switch_gpu = ctk.CTkSwitch(
            row_opts3,
            text=gpu_txt,
            variable=self.gpu_var,
            state="normal" if HAS_NVENC else "disabled"
        )
        self.switch_gpu.pack(side="left")

        # ----------------- НИЖНЯЯ ПАНЕЛЬ: ЗАПУСК И ЛОГИ -----------------
        self.action_frame = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self.action_frame.pack(fill="x", padx=16, pady=(4, 0))

        self.btn_run = ctk.CTkButton(
            self.action_frame,
            text="⚡ СМОНТИРОВАТЬ И УНИКАЛИЗИРОВАТЬ V2",
            font=ctk.CTkFont(size=15, weight="bold"),
            fg_color="#1f6aa5",
            hover_color="#144e7a",
            height=42,
            command=self.run_process
        )
        self.btn_run.pack(fill="x", pady=(2, 4))

        self.progress = ctk.CTkProgressBar(self.action_frame, mode="indeterminate", height=6)
        self.progress.pack(fill="x", pady=(0, 4))
        self.progress.set(0)

        # Консольный лог
        self.log_text = ctk.CTkTextbox(
            self,
            height=130,
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color="#00ff66",
            fg_color="#111116"
        )
        self.log_text.pack(fill="both", expand=True, padx=16, pady=(0, 6))

        # Нижняя полоска с кнопкой открыть папку
        self.bottom_bar = ctk.CTkFrame(self, fg_color="transparent")
        self.bottom_bar.pack(fill="x", padx=16, pady=(0, 8))

        self.lbl_status = ctk.CTkLabel(self.bottom_bar, text="Готов к работе", text_color="#aaaaaa", font=ctk.CTkFont(size=12))
        self.lbl_status.pack(side="left")

        self.btn_open_out = ctk.CTkButton(
            self.bottom_bar,
            text="📂 Открыть папку output",
            width=160,
            height=28,
            fg_color="#33333e",
            hover_color="#444452",
            command=self.open_output_folder
        )
        self.btn_open_out.pack(side="right")

        self.last_output_path = None
        self._init_system_logs()

    def _init_system_logs(self):
        ready_msg = ">> UniqualizerV2 инициализирован.\n"
        if HAS_NVENC:
            ready_msg += ">> Найдена видеокарта с поддержкой NVIDIA NVENC (сверхбыстрый рендер).\n"
        bg_m = get_background_music()
        if bg_m:
            ready_msg += f">> Обнаружена фоновая музыка: {os.path.basename(bg_m)}\n"
        b_path = self.banner_path.get()
        if b_path and os.path.exists(b_path):
            ready_msg += f">> Обнаружен рекламный баннер: {os.path.basename(b_path)} (хромакей 0x00FF00, стоп-кадр)\n"
            self._update_banner_info_label(b_path)
        self.log_text.insert("0.0", ready_msg)
        self.log_text.configure(state="disabled")

    def _on_banner_enable_toggle(self):
        if self.banner_enabled_var.get():
            self.frame_banner_opts.pack(fill="x", padx=14, pady=(2, 10))
        else:
            self.frame_banner_opts.pack_forget()

    def _on_banner_speed_toggle(self):
        self._update_banner_info_label(self.banner_path.get())

    def _set_banner_speed_mode(self, is_13x):
        self.banner_speed_var.set(is_13x)
        self._on_banner_speed_toggle()

    def clear_banner(self):
        self.banner_path.set("")
        self._update_banner_info_label("")

    def _update_banner_info_label(self, path):
        if not path or not os.path.exists(path):
            self.lbl_banner_info.configure(
                text="Баннер не выбран (ролик будет смонтирован без рекламной вставки)",
                text_color="#888888"
            )
            return
        info = get_media_info(path)
        if info:
            raw_dur = info.get('duration', 7.2) or 7.2
            spd = 1.3 if self.banner_speed_var.get() else 1.0
            eff_dur = raw_dur / spd
            aud_str = "Звук: Да" if info.get('has_audio') else "Звук: Нет"
            self.lbl_banner_info.configure(
                text=f"Файл: {os.path.basename(path)} | 1080×490 (25.5% экрана ≥25%) | Длительность: {eff_dur:.1f}с (исх. {raw_dur:.1f}с, {spd}x) | {aud_str}",
                text_color="#00ffcc"
            )

    def _on_color_choice(self, choice):
        if "00FF00" in choice:
            self.entry_hex_color.delete(0, "end")
            self.entry_hex_color.insert(0, "#00FF00")
        elif "54A361" in choice:
            self.entry_hex_color.delete(0, "end")
            self.entry_hex_color.insert(0, "#54A361")
        elif "00B140" in choice:
            self.entry_hex_color.delete(0, "end")
            self.entry_hex_color.insert(0, "#00B140")
        elif "00FF33" in choice:
            self.entry_hex_color.delete(0, "end")
            self.entry_hex_color.insert(0, "#00FF33")

    def _on_chroma_change(self, value):
        val = int(value)
        text = f"Интенсивность удаления хромакея: {val}%"
        if val == 25:
            text += " (Оптимум: плотное тело без просветов)"
        elif val == 50:
            text += " (Рекомендация CapCut)"
        self.lbl_intensity.configure(text=text)

    def _set_avatar_scale(self, val):
        self.scale_slider.set(val)
        self._on_scale_change(val)

    def _on_scale_change(self, value):
        val = int(value)
        px_w = int(1080 * (val / 100.0))
        approx_h = int(px_w * 16 / 9)
        extra = ""
        if val == 42:
            extra = " — по умолчанию"
        elif val == 38:
            extra = " — стиль конкурентов (730px)"
        self.lbl_scale.configure(text=f"Размер аватара (ширина): {val}% (~{px_w}px, высота ~{approx_h}px{extra})")

    def _on_layer_mode_toggle(self):
        is_on = self.layer_mode_var.get()
        if is_on:
            self.frame_offsets.pack(fill="x", padx=14, pady=(2, 10))
            self.switch_layer_mode.configure(text="Включен 3-слойный режим (Размытый фон + Окно сериала 205/492px + ИИ Аватар)")
        else:
            self.frame_offsets.pack_forget()
            self.switch_layer_mode.configure(text="Выключен (Обычный полноэкранный 9:16 режим без размытого фона)")

    def _update_layer_preview_label(self):
        try:
            top = int(self.entry_top_offset.get().strip() or 0)
        except ValueError:
            top = 205
        try:
            bot = int(self.entry_bot_offset.get().strip() or 0)
        except ValueError:
            bot = 492
        h = max(100, 1920 - top - bot)
        self.lbl_window_info.configure(
            text=f"Размер окна: 1080 × {h} px (Вариант А: полное заполнение без полос)"
        )

    def _update_trim_info(self):
        """Валидирует тайминги по маске и обновляет статус длительности в реальном времени."""
        s_sec = self.entry_start.get_seconds()
        e_sec = self.entry_end.get_seconds()

        # Если оба тайминга 0
        if e_sec == 0 and s_sec == 0:
            if self.series_duration > 0:
                self.lbl_trim_status.configure(
                    text=f"⏱ Длительность фрагмента: {format_seconds_to_hms(self.series_duration)} (всё видео)",
                    text_color="#00ffcc"
                )
            else:
                self.lbl_trim_status.configure(
                    text="⏱ Длительность фрагмента: всё видео (файл не выбран)",
                    text_color="#888888"
                )
            self.entry_start.configure(border_color="#3b8ed0")
            self.entry_end.configure(border_color="#3b8ed0")
            return

        diff = e_sec - s_sec
        if diff <= 0:
            self.lbl_trim_status.configure(
                text=f"⚠️ Ошибка: Конец ({self.entry_end.get()}) должен быть строго больше Начала ({self.entry_start.get()})!",
                text_color="#ff5555"
            )
            self.entry_end.configure(border_color="#ff5555")
        elif self.series_duration > 0 and e_sec > self.series_duration + 0.5:
            self.lbl_trim_status.configure(
                text=f"⏱ Длина фрагмента: {format_seconds_to_hms(diff)} ({int(diff)} сек) | ⚠️ Конец превышает длину видео ({format_seconds_to_hms(self.series_duration)})",
                text_color="#ffbb00"
            )
            self.entry_end.configure(border_color="#ffbb00")
        else:
            self.lbl_trim_status.configure(
                text=f"⏱ Длительность фрагмента: {format_seconds_to_hms(diff)} ({int(diff)} сек)",
                text_color="#00ffcc"
            )
            self.entry_start.configure(border_color="#3b8ed0")
            self.entry_end.configure(border_color="#3b8ed0")

    def _set_end_to_video_length(self):
        if self.series_duration > 0:
            self.entry_end.set_seconds(self.series_duration)
        else:
            self.entry_end.set_seconds(0)
        self._update_trim_info()

    def _add_duration_preset(self, seconds_to_add):
        start_sec = self.entry_start.get_seconds()
        target_end = start_sec + seconds_to_add
        if self.series_duration > 0 and target_end > self.series_duration:
            target_end = self.series_duration
        self.entry_end.set_seconds(target_end)
        self._update_trim_info()

    def _reset_trim_to_full(self):
        self.entry_start.set_seconds(0)
        if self.series_duration > 0:
            self.entry_end.set_seconds(self.series_duration)
        else:
            self.entry_end.set_seconds(0)
        self._update_trim_info()

    def select_file(self, var, default_subdir, info_label):
        script_dir = os.path.dirname(os.path.abspath(__file__))
        init_dir = script_dir
        if default_subdir and os.path.exists(os.path.join(script_dir, default_subdir)):
            init_dir = os.path.join(script_dir, default_subdir)
        elif os.path.exists(os.path.join(script_dir, "v2 test materials")):
            init_dir = os.path.join(script_dir, "v2 test materials")
        path = filedialog.askopenfilename(
            title="Выберите видео",
            initialdir=init_dir,
            filetypes=[("Video files", "*.mp4 *.mov *.avi *.mkv *.webm")]
        )
        if path:
            var.set(path)
            info = get_media_info(path)
            if info:
                dur_str = format_seconds_to_hms(info['duration'])
                aud_str = "Звук: Да" if info['has_audio'] else "Звук: Нет"
                info_label.configure(
                    text=f"Разрешение: {info['width']}x{info['height']} | Длительность: {dur_str} | FPS: {info['fps']} | {aud_str}",
                    text_color="#4da6ff"
                )
                if var == self.series_path:
                    self.series_duration = info['duration']
                    self.entry_start.set_seconds(0)
                    self.entry_end.set_seconds(info['duration'])
                    self._update_trim_info()
                elif var == self.avatar_path:
                    detected_col = detect_chroma_color(path)
                    if detected_col:
                        self.entry_hex_color.delete(0, "end")
                        self.entry_hex_color.insert(0, detected_col)
                        self.color_choice_var.set(f"Авто: {detected_col}")
                        self.log(f">> Автоматически определен цвет фона аватара: {detected_col}")
                elif var == self.banner_path:
                    self._update_banner_info_label(path)

    def log(self, message):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def open_output_folder(self):
        script_dir = os.path.dirname(os.path.abspath(__file__))
        out_dir = os.path.join(script_dir, "output")
        if not os.path.exists(out_dir):
            os.makedirs(out_dir, exist_ok=True)
        if sys.platform == 'win32':
            os.startfile(out_dir)
        else:
            subprocess.run(["open", out_dir])

    def run_process(self):
        series = self.series_path.get()
        avatar = self.avatar_path.get()

        if not series or not avatar:
            messagebox.showerror("Ошибка", "Пожалуйста, выберите оба видео:\n1. Сериал (16:9)\n2. ИИ Аватар (Green Screen)")
            return

        # Парсинг времени обрезки из маскированных полей
        t_start_val = self.entry_start.get_seconds()
        t_end_val = self.entry_end.get_seconds()

        t_start = None
        t_end = None

        # Проверяем, выбрано ли всё видео или фрагмент
        is_full_video = (
            t_start_val == 0 and 
            (t_end_val == 0 or (self.series_duration > 0 and abs(t_end_val - self.series_duration) < 0.5))
        )

        if not is_full_video:
            if t_end_val <= t_start_val and t_end_val > 0:
                messagebox.showerror(
                    "Ошибка тайминга",
                    f"Время конца ({self.entry_end.get()}) должно быть строго больше времени начала ({self.entry_start.get()})!"
                )
                return
            if t_start_val > 0:
                t_start = t_start_val
            if t_end_val > 0:
                t_end = t_end_val

        # Позиция аватара
        pos_raw = self.pos_segment.get()
        pos_map = {"По центру": "center", "Справа": "right", "Слева": "left"}
        avatar_pos = pos_map.get(pos_raw, "center")

        # Цвет хромакея
        hex_col = self.entry_hex_color.get().strip() or "#00FF00"

        # Отступ
        try:
            b_offset = int(self.offset_entry.get().strip() or 0)
        except ValueError:
            b_offset = 0

        # Параметры 3-слойного режима
        layer_mode = self.layer_mode_var.get()
        try:
            top_off = int(self.entry_top_offset.get().strip() or 205)
        except ValueError:
            top_off = 205
        try:
            bot_off = int(self.entry_bot_offset.get().strip() or 492)
        except ValueError:
            bot_off = 492

        chroma_val = int(self.chroma_slider.get())
        despill_val = self.despill_var.get()
        scale_val = int(self.scale_slider.get())
        uniq_vid = self.uniq_vid_var.get()
        uniq_aud = self.uniq_aud_var.get()
        music_val = self.music_var.get()
        gpu_val = self.gpu_var.get()

        # Параметры баннера
        use_banner = self.banner_enabled_var.get() and bool(self.banner_path.get().strip())
        b_path = self.banner_path.get().strip() if use_banner else None
        b_speed = 1.3 if self.banner_speed_var.get() else 1.0

        self.btn_run.configure(state="disabled", text="⏳ ОБРАБОТКА И РЕНДЕР...", fg_color="#555566")
        self.progress.start()
        self.lbl_status.configure(text="Идет рендеринг...", text_color="#ffcc00")

        threading.Thread(
            target=self._worker,
            args=(
                series, avatar, chroma_val, hex_col, despill_val, scale_val, avatar_pos,
                b_offset, uniq_vid, uniq_aud, music_val, gpu_val,
                t_start, t_end, layer_mode, top_off, bot_off,
                b_path, b_speed
            ),
            daemon=True
        ).start()

    def _worker(
        self, series, avatar, chroma_val, hex_col, despill_val, scale_val, avatar_pos,
        b_offset, uniq_vid, uniq_aud, music_val, gpu_val,
        t_start, t_end, layer_mode, top_off, bot_off,
        b_path, b_speed
    ):
        success, out_path = process_video_v2(
            series_path=series,
            avatar_path=avatar,
            chroma_intensity=chroma_val,
            chroma_color=hex_col,
            chroma_despill=despill_val,
            avatar_scale_pct=scale_val,
            avatar_position=avatar_pos,
            avatar_bottom_offset=b_offset,
            avatar_audio_enabled=False,
            uniqualize_video=uniq_vid,
            uniqualize_audio=uniq_aud,
            enable_music=music_val,
            use_gpu=gpu_val,
            trim_start=t_start,
            trim_end=t_end,
            use_layered_mode=layer_mode,
            layer_top_offset=top_off,
            layer_bottom_offset=bot_off,
            banner_path=b_path,
            banner_speed=b_speed,
            log_callback=self.log
        )
        self.after(0, self._on_finish, success, out_path)

    def _on_finish(self, success, out_path):
        self.progress.stop()
        self.progress.set(1.0 if success else 0)
        self.btn_run.configure(state="normal", text="⚡ СМОНТИРОВАТЬ И УНИКАЛИЗИРОВАТЬ V2", fg_color="#1f6aa5")
        if success:
            self.last_output_path = out_path
            self.lbl_status.configure(text="✅ Готово! Файл сохранен в output", text_color="#00ff66")
            messagebox.showinfo("Успех", f"Видео успешно смонтировано и уникализировано!\n\nФайл сохранён в папку output:\n{os.path.basename(out_path)}")
        else:
            self.lbl_status.configure(text="❌ Ошибка при обработке", text_color="#ff4444")
            messagebox.showerror("Ошибка", "Во время обработки произошла ошибка. Проверьте детали в логе консоли.")


def main():
    if len(sys.argv) >= 3:
        # CLI режим: python uniqualizerV2.py <series_video> <avatar_video> [banner_video]
        series_v = sys.argv[1]
        avatar_v = sys.argv[2]
        banner_v = sys.argv[3] if len(sys.argv) >= 4 else (os.path.join("bannerNatria", "NATRIA_VPN.mp4") if os.path.exists("bannerNatria/NATRIA_VPN.mp4") else None)
        if not os.path.exists(series_v) or not os.path.exists(avatar_v):
            print("Ошибка: Указанные входные файлы не найдены!")
            sys.exit(1)
        success, out = process_video_v2(series_v, avatar_v, banner_path=banner_v, log_callback=print)
        sys.exit(0 if success else 1)
    else:
        # GUI режим
        app = AppV2()
        app.mainloop()


if __name__ == "__main__":
    main()
