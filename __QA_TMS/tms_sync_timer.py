import argparse
import configparser
import csv
import json
import random
import os
import sys
import time
from datetime import datetime
from dataclasses import dataclass, asdict
from typing import List, Optional

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys
from selenium.common.exceptions import (
    TimeoutException,
    NoSuchElementException,
    ElementClickInterceptedException,
    StaleElementReferenceException,
    WebDriverException,
)

try:
    from webdriver_manager.chrome import ChromeDriverManager
    from webdriver_manager.microsoft import EdgeChromiumDriverManager
except Exception:  # pragma: no cover
    ChromeDriverManager = EdgeChromiumDriverManager = None


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def parse_selector(selector: str):
    selector = selector.strip()
    if selector.startswith("css:"):
        return (By.CSS_SELECTOR, selector[len("css:"):])
    if selector.startswith("xpath:"):
        return (By.XPATH, selector[len("xpath:"):])
    # default: CSS
    return (By.CSS_SELECTOR, selector)


def _safe_split_selectors(s: str) -> List[str]:
    # Split on commas that are NOT inside quotes or parentheses.
    parts: List[str] = []
    cur = []
    depth = 0
    in_s = False
    in_d = False
    esc = False
    for ch in s:
        if ch == "\\" and not esc:
            esc = True
            cur.append(ch)
            continue
        if ch == "'" and not in_d and not esc:
            in_s = not in_s
            cur.append(ch)
            continue
        if ch == '"' and not in_s and not esc:
            in_d = not in_d
            cur.append(ch)
            continue
        if ch == '(' and not in_s and not in_d:
            depth += 1
            cur.append(ch)
            continue
        if ch == ')' and not in_s and not in_d and depth > 0:
            depth -= 1
            cur.append(ch)
            continue
        if ch == ',' and depth == 0 and not in_s and not in_d:
            part = ''.join(cur).strip()
            if part:
                parts.append(part)
            cur = []
        else:
            cur.append(ch)
        esc = False
    tail = ''.join(cur).strip()
    if tail:
        parts.append(tail)
    return parts if parts else ([] if not s.strip() else [s.strip()])


def first_locator(selectors: str):
    for raw in [s for s in _safe_split_selectors(selectors) if s.strip()]:
        by, loc = parse_selector(raw)
        yield by, loc


def find_first(driver, selectors: str):
    for by, loc in first_locator(selectors):
        try:
            elem = driver.find_element(by, loc)
            if elem:
                return elem
        except Exception:
            continue
    raise NoSuchElementException(f"No se encontrÃ³ ninguno de: {selectors}")


def wait_visible(driver, selectors: str, timeout: int):
    last_err = None
    for by, loc in first_locator(selectors):
        try:
            return WebDriverWait(driver, timeout).until(EC.visibility_of_element_located((by, loc)))
        except Exception as e:
            last_err = e
            continue
    if last_err:
        raise last_err
    raise TimeoutException(f"Timeout esperando: {selectors}")


def wait_clickable(driver, selectors: str, timeout: int):
    last_err = None
    for by, loc in first_locator(selectors):
        try:
            return WebDriverWait(driver, timeout).until(EC.element_to_be_clickable((by, loc)))
        except Exception as e:
            last_err = e
            continue
    if last_err:
        raise last_err
    raise TimeoutException(f"Timeout esperando clickable: {selectors}")


def wait_invisible(driver, selectors: str, timeout: int) -> bool:
    last_err = None
    for by, loc in first_locator(selectors):
        try:
            WebDriverWait(driver, timeout).until(EC.invisibility_of_element_located((by, loc)))
            return True
        except Exception as e:
            last_err = e
            continue
    return False


def wait_visible_in(driver, context, selectors: str, timeout: int):
    last_err = None
    for by, loc in first_locator(selectors):
        try:
            return WebDriverWait(driver, timeout).until(lambda d: (
                context.find_element(by, loc).is_displayed() and context.find_element(by, loc)
            ))
        except Exception as e:
            last_err = e
            continue
    if last_err:
        raise last_err
    raise TimeoutException(f"Timeout esperando (in-context): {selectors}")


def wait_clickable_in(driver, context, selectors: str, timeout: int):
    last_err = None
    for by, loc in first_locator(selectors):
        try:
            def _pred(d):
                el = context.find_element(by, loc)
                return el if (el.is_displayed() and el.is_enabled()) else False
            return WebDriverWait(driver, timeout).until(_pred)
        except Exception as e:
            last_err = e
            continue
    if last_err:
        raise last_err
    raise TimeoutException(f"Timeout esperando clickable (in-context): {selectors}")

def wait_invisible_text_anywhere(driver, texts: List[str], timeout: int):
    end = time.time() + timeout
    lowered = [t.lower() for t in texts if t]
    while time.time() < end:
        body = driver.page_source.lower()
        if not any(t in body for t in lowered):
            return True
        time.sleep(0.25)
    return False


def wait_text_anywhere(driver, texts: List[str], timeout: int) -> bool:
    end = time.time() + timeout
    lowered = [t.lower() for t in texts if t]
    while time.time() < end:
        body = driver.page_source.lower()
        if any(t in body for t in lowered):
            return True
        time.sleep(0.25)
    return False


def safe_click(driver, selectors: str, timeout: int, overlay_selector: str = "", retries: int = 3):
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            el = wait_clickable(driver, selectors, timeout)
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
            try:
                el.click()
            except ElementClickInterceptedException as e:
                last_exc = e
                if overlay_selector:
                    wait_invisible(driver, overlay_selector, timeout)
                driver.execute_script("arguments[0].click();", el)
            return True
        except Exception as e:
            last_exc = e
            time.sleep(0.5)
            continue
    if last_exc:
        raise last_exc
    raise TimeoutException(f"No se pudo clickear: {selectors}")


@dataclass
class RunMetrics:
    timestamp: str
    portal_boot_ms: int
    login_ms: int
    transports_nav_ms: int


@dataclass
class SyncMetrics:
    transport_number: str
    start_iso: str
    end_iso: str
    duration_ms: int
    status: str
    note: str = ""


def read_config(path: str) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser()
    with open(path, "r", encoding="utf-8") as f:
        cfg.read_file(f)
    return cfg


def get_list_from_cfg(cfg: configparser.ConfigParser, section: str, key: str) -> List[str]:
    raw = cfg.get(section, key, fallback="").strip()
    if not raw:
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]


def ensure_dir(path: str):
    os.makedirs(path, exist_ok=True)


def clean_directory(path: str):
    try:
        for name in os.listdir(path):
            p = os.path.join(path, name)
            try:
                if os.path.isfile(p) or os.path.islink(p):
                    os.remove(p)
                else:
                    import shutil
                    shutil.rmtree(p)
            except Exception:
                pass
    except FileNotFoundError:
        os.makedirs(path, exist_ok=True)


def build_driver(browser: str, headless: bool):
    browser = (browser or "chrome").lower()
    if browser == "chrome":
        opts = webdriver.ChromeOptions()
        if headless:
            opts.add_argument("--headless=new")
        opts.add_argument("--window-size=1600,1000")
        if ChromeDriverManager:
            return webdriver.Chrome(ChromeDriverManager().install(), options=opts)
        return webdriver.Chrome(options=opts)
    elif browser == "edge":
        opts = webdriver.EdgeOptions()
        if headless:
            opts.add_argument("--headless=new")
        opts.add_argument("--window-size=1600,1000")
        if EdgeChromiumDriverManager:
            return webdriver.Edge(EdgeChromiumDriverManager().install(), options=opts)
        return webdriver.Edge(options=opts)
    else:
        raise ValueError(f"Navegador no soportado: {browser}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="TMS Sync Timer")
    parser.add_argument("--config", default=os.path.join("__QA_TMS", "tms_config.ini"))
    args = parser.parse_args(argv)

    cfg = read_config(args.config)
    cfg_path = os.path.abspath(args.config)
    cfg_dir = os.path.dirname(cfg_path)

    url_login = cfg.get("site", "url_login")
    url_transports = cfg.get("site", "url_transports")
    username = cfg.get("auth", "username")
    password = cfg.get("auth", "password")

    browser = cfg.get("run", "browser", fallback="chrome")
    headless = cfg.getboolean("run", "headless", fallback=False)
    timeout = cfg.getint("run", "timeout_seconds", fallback=60)
    per_selector_to = cfg.getint("run", "per_selector_timeout_seconds", fallback=8)
    screenshots = cfg.getboolean("run", "screenshots", fallback=True)
    results_dir = cfg.get("run", "results_dir", fallback=os.path.join("__QA_TMS", "results"))
    if not os.path.isabs(results_dir):
        rd_rel = results_dir.replace("\\", "/")
        base = os.path.basename(cfg_dir).replace("\\", "/")
        if rd_rel.startswith(base + "/"):
            rd_rel = rd_rel[len(base) + 1 :]
        results_dir = os.path.join(cfg_dir, rd_rel)
    ensure_dir(results_dir)
    clean_flag = cfg.getboolean("run", "clean_results_on_start", fallback=False)
    if clean_flag:
        clean_directory(results_dir)

    login_user_sel = cfg.get("selectors", "login_user")
    login_pass_sel = cfg.get("selectors", "login_pass")
    login_submit_sel = cfg.get("selectors", "login_submit")
    nav_transportes_link = cfg.get("selectors", "nav_transportes_link", fallback="")
    sync_open_button = cfg.get("selectors", "sync_open_button")
    sync_modal = cfg.get("selectors", "sync_modal")
    sync_input = cfg.get("selectors", "sync_input")
    sync_submit = cfg.get("selectors", "sync_submit")
    sync_close_btn = cfg.get("selectors", "sync_close_button", fallback="")
    overlay_backdrop = cfg.get("selectors", "overlay_backdrop", fallback="")

    nums = get_list_from_cfg(cfg, "sync", "transport_numbers")
    nums_file = cfg.get("sync", "transport_numbers_file", fallback="").strip()
    if nums_file:
        if not os.path.isabs(nums_file):
            nf_rel = nums_file.replace("\\", "/")
            base = os.path.basename(cfg_dir).replace("\\", "/")
            if nf_rel.startswith(base + "/"):
                nf_rel = nf_rel[len(base) + 1 :]
            nums_file = os.path.join(cfg_dir, nf_rel)
        with open(nums_file, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith('#'):
                    continue
                nums.append(s)
    if not nums:
        print("[WARN] No hay transport_numbers definidos.")

    progress_texts = get_list_from_cfg(cfg, "sync", "progress_text_contains")
    finish_texts = get_list_from_cfg(cfg, "sync", "finish_text_contains")
    finish_selector = cfg.get("sync", "finish_selector", fallback="").strip()
    # Mensajes/indicadores de error temprano (por ejemplo: "No se encontró el transporte ...")
    error_texts = get_list_from_cfg(cfg, "sync", "error_text_contains")
    error_selector = cfg.get("sync", "error_selector", fallback="").strip()
    max_sync_seconds = cfg.getint("sync", "max_sync_seconds", fallback=600)

    # Pausa aleatoria entre sincronizaciones
    min_pause = cfg.getfloat("run", "min_pause_seconds", fallback=5.0)
    max_pause = cfg.getfloat("run", "max_pause_seconds", fallback=240.0)
    if max_pause < min_pause:
        max_pause = min_pause

    driver = build_driver(browser, headless)
    driver.set_page_load_timeout(timeout)
    wait = WebDriverWait(driver, timeout)

    run_metrics = RunMetrics(timestamp=now_iso(), portal_boot_ms=0, login_ms=0, transports_nav_ms=0)
    sync_metrics: List[SyncMetrics] = []

    try:
        run_start = time.perf_counter()
        t0 = time.perf_counter()
        driver.get(url_login)
        wait_visible(driver, login_user_sel, per_selector_to)
        portal_boot = int((time.perf_counter() - t0) * 1000)
        run_metrics.portal_boot_ms = portal_boot
        if screenshots:
            driver.save_screenshot(os.path.join(results_dir, "01_login_loaded.png"))

        # Login
        user_el = find_first(driver, login_user_sel)
        pass_el = wait_visible(driver, login_pass_sel, per_selector_to)
        user_el.clear(); user_el.send_keys(username)
        pass_el.clear(); pass_el.send_keys(password)
        t1 = time.perf_counter()
        wait_clickable(driver, login_submit_sel, per_selector_to).click()

        # Esperar HOME: menÃº visible o enlace Transportes
        if nav_transportes_link:
            wait_visible(driver, nav_transportes_link, timeout)
        else:
            # fallback: cualquier elemento de menÃº lateral
            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "nav, aside, [role='navigation']")))
        run_metrics.login_ms = int((time.perf_counter() - t1) * 1000)
        if screenshots:
            driver.save_screenshot(os.path.join(results_dir, "02_home.png"))

        # Ir a Transportes
        t2 = time.perf_counter()
        if url_transports:
            driver.get(url_transports)
        else:
            # como fallback, click en enlace de menÃº
            if nav_transportes_link:
                wait_clickable(driver, nav_transportes_link, per_selector_to).click()
        wait_visible(driver, sync_open_button, timeout)
        run_metrics.transports_nav_ms = int((time.perf_counter() - t2) * 1000)
        if screenshots:
            driver.save_screenshot(os.path.join(results_dir, "03_transports.png"))

        # Procesar sincronizaciones
        for idx, num in enumerate(nums):
            try:
                # Asegurar que no haya overlay antes de abrir el modal
                if overlay_backdrop:
                    wait_invisible(driver, overlay_backdrop, timeout=per_selector_to)
                opened = False
                open_to = max(per_selector_to * 2, 15)
                for _ in range(3):
                    safe_click(driver, sync_open_button, per_selector_to, overlay_selector=overlay_backdrop, retries=2)
                    try:
                        # Modal abierto cuando el contenedor y el input están visibles/clickables
                        modal_el = wait_visible(driver, sync_modal, open_to)
                        wait_clickable_in(driver, modal_el, sync_input, open_to)
                        opened = True
                        break
                    except Exception:
                        time.sleep(0.7)
                        continue
                if not opened:
                    if screenshots:
                        driver.save_screenshot(os.path.join(results_dir, f"open_modal_failed_{num}.png"))
                    raise TimeoutException("No se abrió el modal de sincronización (input no clickable)")
                modal_el = wait_visible(driver, sync_modal, per_selector_to)
                inp = wait_clickable_in(driver, modal_el, sync_input, per_selector_to)
                inp.clear(); inp.send_keys(num)
                time.sleep(0.2)
                # forzar blur/validación del form
                inp.send_keys(Keys.TAB)

                # Lanzar sincronización
                start = datetime.now(); t_sync0 = time.perf_counter()
                try:
                    btn = wait_clickable_in(driver, modal_el, sync_submit, per_selector_to)
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                    try:
                        btn.click()
                    except Exception:
                        driver.execute_script("arguments[0].click();", btn)
                except Exception:
                    # Fallback: Enter desde el input
                    try:
                        inp.send_keys(Keys.ENTER)
                    except Exception:
                        pass

                # Opcional: detectar "Sincronizando" para marcar inicio real
                started = False
                if progress_texts:
                    if wait_text_anywhere(driver, progress_texts, timeout=10):
                        started = True
                if not started:
                    started = True  # asumimos que empezÃ³ al clickear

                # Criterios de fin
                finished = False
                note = ""
                status = ""
                # Detección temprana de errores (toasts/mensajes) para evitar esperar el timeout
                # Intentamos detectar rápidamente mensajes como "No se encontró el transporte ..."
                if not finished and (error_selector or error_texts):
                    quick_err_to = min(max(per_selector_to, 6), 15)
                    try:
                        if error_selector:
                            try:
                                wait_visible(driver, error_selector, quick_err_to)
                                finished = True
                                note = f"error_selector: {error_selector}"
                            except Exception:
                                pass
                        if (not finished) and error_texts:
                            if wait_text_anywhere(driver, error_texts, timeout=quick_err_to):
                                finished = True
                                note = f"error_texts: {','.join(error_texts)}"
                        if finished:
                            # Marca especial para análisis: no encontrado / error temprano
                            status = "not_found"
                    except Exception:
                        pass
                if finish_selector:
                    try:
                        wait_visible(driver, finish_selector, max_sync_seconds)
                        finished = True
                        note = f"finish_selector: {finish_selector}"
                    except Exception:
                        finished = False

                if not finished and finish_texts:
                    if wait_text_anywhere(driver, finish_texts, timeout=max_sync_seconds):
                        finished = True
                        note = f"finish_texts: {','.join(finish_texts)}"

                if not finished and progress_texts:
                    # esperar a que desaparezca "Sincronizando"
                    if wait_invisible_text_anywhere(driver, progress_texts, timeout=max_sync_seconds):
                        finished = True
                        note = note or "progress disappeared"

                if not finished:
                    # Ãºltimo recurso: botÃ³n de sincronizar vuelve a estar clickable
                    try:
                        wait_clickable(driver, sync_open_button, max_sync_seconds)
                        finished = True
                        note = note or "sync button clickable"
                    except Exception:
                        finished = False

                end = datetime.now(); duration_ms = int((time.perf_counter() - t_sync0) * 1000)
                if not status:
                    status = "success" if finished else "timeout"

                sync_metrics.append(SyncMetrics(
                    transport_number=num,
                    start_iso=start.isoformat(timespec="seconds"),
                    end_iso=end.isoformat(timespec="seconds"),
                    duration_ms=duration_ms,
                    status=status,
                    note=note,
                ))
                print(f"[SYNC] {num}: {duration_ms} ms ({status}) {note}")
                if screenshots:
                    driver.save_screenshot(os.path.join(results_dir, f"sync_{num}_{status}.png"))

                # Intentar cerrar modal y esperar desapariciÃ³n de overlay antes de la siguiente iteraciÃ³n
                try:
                    if sync_close_btn:
                        btn = find_first(driver, sync_close_btn)
                        if btn and btn.is_displayed():
                            btn.click()
                except Exception:
                    pass
                # Esperar cierre de modal y overlay
                wait_invisible(driver, sync_modal, timeout=per_selector_to)
                if overlay_backdrop:
                    wait_invisible(driver, overlay_backdrop, timeout=per_selector_to)
            except Exception as e:
                end = datetime.now(); duration_ms = int((time.perf_counter() - t_sync0) * 1000) if 't_sync0' in locals() else 0
                sync_metrics.append(SyncMetrics(
                    transport_number=num,
                    start_iso=start.isoformat(timespec="seconds") if 'start' in locals() else now_iso(),
                    end_iso=end.isoformat(timespec="seconds"),
                    duration_ms=duration_ms,
                    status="error",
                    note=f"{type(e).__name__}: {e}",
                ))
                print(f"[ERROR] Sync {num}: {type(e).__name__}: {e}")
                # Si la sesión del driver murió, detenemos el loop
                if isinstance(e, WebDriverException) and 'invalid session id' in str(e).lower():
                    break

            # Pausa aleatoria entre transacciones si quedan pendientes
            if idx < len(nums) - 1 and max_pause > 0:
                wait_s = random.uniform(min_pause, max_pause)
                print(f"[PAUSE] Esperando {wait_s:.1f}s antes del próximo sync...")
                time.sleep(wait_s)

    finally:
        try:
            driver.quit()
        except Exception:
            pass

    # Persistir resultados
    ensure_dir(results_dir)
    csv_path = os.path.join(results_dir, "sync_times.csv")
    json_path = os.path.join(results_dir, "sync_times.json")
    series_path = os.path.join(results_dir, "sync_times_series.csv")

    # CSV
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", run_metrics.timestamp])
        w.writerow(["portal_boot_ms", run_metrics.portal_boot_ms])
        w.writerow(["login_ms", run_metrics.login_ms])
        w.writerow(["transports_nav_ms", run_metrics.transports_nav_ms])
        w.writerow([])
        w.writerow(["transport_number", "start_iso", "end_iso", "duration_ms", "duration_s", "status", "note"])
        for m in sync_metrics:
            w.writerow([m.transport_number, m.start_iso, m.end_iso, m.duration_ms, round(m.duration_ms/1000.0,3), m.status, m.note])

    # CSV serie temporal con promedio acumulado (segundos)
    total = 0.0
    with open(series_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "seq", "transport_number", "duration_ms", "duration_s", "avg_s", "status", "note"])
        for i, m in enumerate(sync_metrics, start=1):
            s = m.duration_ms/1000.0
            total += s
            avg = total / i
            w.writerow([run_metrics.timestamp, i, m.transport_number, m.duration_ms, round(s,3), round(avg,3), m.status, m.note])

    # JSON
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({
            "run": asdict(run_metrics),
            "syncs": [asdict(m) for m in sync_metrics],
        }, f, ensure_ascii=False, indent=2)

    # Reporte HTML con análisis básico
    try:
        total_run_s = (time.perf_counter() - run_start) if 'run_start' in locals() else 0.0
        successes = [m for m in sync_metrics if m.status == "success"]
        count_ok = len(successes)
        avg_s = round(sum(m.duration_ms for m in successes)/1000.0/count_ok, 3) if count_ok else 0.0
        max_m = max(successes, key=lambda m: m.duration_ms) if successes else None
        min_m = min(successes, key=lambda m: m.duration_ms) if successes else None

        report_path = os.path.join(results_dir, "report.html")
        def esc(x: str) -> str:
            return (x or "").replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")

        rows = []
        for m in sync_metrics:
            rows.append(
                f"<tr><td>{esc(m.transport_number)}</td><td>{esc(m.start_iso)}</td><td>{esc(m.end_iso)}</td>"
                f"<td style='text-align:right'>{m.duration_ms}</td><td style='text-align:right'>{m.duration_ms/1000.0:.3f}</td>"
                f"<td>{esc(m.status)}</td><td>{esc(m.note)}</td></tr>"
            )
        max_html = f"{esc(max_m.transport_number)} ({max_m.duration_ms/1000.0:.3f}s)" if max_m else "-"
        min_html = f"{esc(min_m.transport_number)} ({min_m.duration_ms/1000.0:.3f}s)" if min_m else "-"
        with open(report_path, "w", encoding="utf-8") as rf:
            rf.write(f"""<!doctype html>
<html lang='es'>
<head>
  <meta charset='utf-8'>
  <title>TMS Sync Report</title>
  <style>
    body {{ font-family: system-ui, -apple-system, Segoe UI, Arial, sans-serif; margin: 24px; }}
    .meta {{ color: #444; margin-bottom: 16px; }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fit,minmax(220px,1fr)); gap: 12px; margin-bottom: 18px; }}
    .card {{ border: 1px solid #ddd; border-radius: 8px; padding: 12px; background: #fafafa; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ border: 1px solid #eee; padding: 6px 8px; }}
    th {{ background: #f3f3f3; text-align: left; }}
  </style>
</head>
<body>
  <h1>TMS Sync Report</h1>
  <div class='meta'>Ejecutado: {esc(run_metrics.timestamp)} — Duración total: {total_run_s:.1f}s</div>
  <div class='cards'>
    <div class='card'><div>Transportes probados</div><div style='font-size:24px'>{len(sync_metrics)}</div></div>
    <div class='card'><div>Éxitos</div><div style='font-size:24px;color:#0a0'>{count_ok}</div></div>
    <div class='card'><div>Promedio (éxitos)</div><div style='font-size:24px'>{avg_s:.3f}s</div></div>
    <div class='card'><div>Más lento</div><div style='font-size:24px'>{max_html}</div></div>
    <div class='card'><div>Más rápido</div><div style='font-size:24px'>{min_html}</div></div>
  </div>
  <table>
    <thead>
      <tr><th>Transporte</th><th>Inicio</th><th>Fin</th><th>ms</th><th>s</th><th>Status</th><th>Nota</th></tr>
    </thead>
    <tbody>
      {''.join(rows)}
    </tbody>
  </table>
</body>
</html>
""")
        # Mensaje en consola con resumen
        print(f"[SUMMARY] OK={count_ok}/{len(sync_metrics)} avg={avg_s:.3f}s total_run={total_run_s:.1f}s slowest={max_html} fastest={min_html}")
        print(f"[REPORT] HTML: {report_path}")
    except Exception as _:
        pass

    print(f"\n[RESULT] Login boot/login/nav ms: {run_metrics.portal_boot_ms}/{run_metrics.login_ms}/{run_metrics.transports_nav_ms}")
    print(f"[RESULT] Escribí resultados en: {csv_path}, {json_path} y {series_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())


