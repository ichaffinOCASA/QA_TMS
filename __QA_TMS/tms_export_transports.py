import argparse
import configparser
import csv
import os
import re
import time
from typing import List, Tuple

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys


def read_config(path: str) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser()
    with open(path, "r", encoding="utf-8-sig") as f:
        cfg.read_file(f)
    return cfg


def parse_selector(selector: str) -> Tuple[str, str]:
    s = (selector or "").strip()
    if s.startswith("css:"):
        return (By.CSS_SELECTOR, s[len("css:"):])
    if s.startswith("xpath:"):
        return (By.XPATH, s[len("xpath:"):])
    return (By.CSS_SELECTOR, s)


def build_driver(browser: str, headless: bool):
    browser = (browser or "chrome").lower()
    if browser == "chrome":
        opts = webdriver.ChromeOptions()
        if headless:
            opts.add_argument("--headless=new")
        opts.add_argument("--window-size=1600,1000")
        return webdriver.Chrome(options=opts)
    elif browser == "edge":
        opts = webdriver.EdgeOptions()
        if headless:
            opts.add_argument("--headless=new")
        opts.add_argument("--window-size=1600,1000")
        return webdriver.Edge(options=opts)
    else:
        raise ValueError(f"Navegador no soportado: {browser}")


def _safe_split_selectors(s: str) -> List[str]:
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
    for raw in [s for s in _safe_split_selectors(selectors or "") if s.strip()]:
        by, loc = parse_selector(raw)
        yield by, loc


def wait_visible(driver, selectors: str, timeout: int):
    last = None
    for by, loc in first_locator(selectors):
        try:
            return WebDriverWait(driver, timeout).until(EC.visibility_of_element_located((by, loc)))
        except Exception as e:
            last = e
            continue
    if last:
        raise last
    raise TimeoutError(f"Timeout esperando: {selectors}")


def wait_all_present(driver, selectors: str, timeout: int):
    last = None
    for by, loc in first_locator(selectors):
        try:
            return WebDriverWait(driver, timeout).until(EC.presence_of_all_elements_located((by, loc)))
        except Exception as e:
            last = e
            continue
    if last:
        raise last
    raise TimeoutError(f"Timeout esperando (present all): {selectors}")


def wait_clickable(driver, selectors: str, timeout: int):
    last = None
    for by, loc in first_locator(selectors):
        try:
            return WebDriverWait(driver, timeout).until(EC.element_to_be_clickable((by, loc)))
        except Exception as e:
            last = e
            continue
    if last:
        raise last
    raise TimeoutError(f"Timeout esperando clickable: {selectors}")


def text(el) -> str:
    try:
        return (el.text or "").strip()
    except Exception:
        return ""


def guess_plate(row_text: str) -> str:
    # Patentes modernas (AA123AA), antiguas (ABC123), formatos con números/letras y posibles guiones
    pats = re.findall(r"\b[A-Z]{2}\d{3}[A-Z]{2}\b|\b[A-Z]{3}\d{3}\b|\b[A-Z0-9]{5,8}\b", row_text)
    return pats[0] if pats else ""


def guess_transport(row_text: str) -> str:
    m = re.search(r"\b\d{6,}\b", row_text)
    return m.group(0) if m else ""


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Exportar transportes desde BO → transports.csv")
    p.add_argument("--config", default=os.path.join("__QA_TMS", "tms_config.ini"))
    p.add_argument("--boca", default="RDI-4")
    p.add_argument("--output", default=os.path.join("__QA_TMS", "transports.csv"))
    args = p.parse_args(argv)

    cfg = read_config(args.config)

    url_login = cfg.get("site", "url_login")
    url_transports = cfg.get("site", "url_transports")
    username = cfg.get("auth", "username")
    password = cfg.get("auth", "password")

    browser = cfg.get("run", "browser", fallback="chrome")
    headless = cfg.getboolean("run", "headless", fallback=False)
    timeout = cfg.getint("run", "timeout_seconds", fallback=60)
    per_selector_to = cfg.getint("run", "per_selector_timeout_seconds", fallback=12)
    screenshots = cfg.getboolean("run", "screenshots", fallback=False)
    results_dir = cfg.get("run", "results_dir", fallback=os.path.join("__QA_TMS", "results"))

    login_user_sel = cfg.get("selectors", "login_user")
    login_pass_sel = cfg.get("selectors", "login_pass")
    login_submit_sel = cfg.get("selectors", "login_submit")
    nav_transportes_link = cfg.get("selectors", "nav_transportes_link", fallback="")
    sync_open_button = cfg.get("selectors", "sync_open_button", fallback="")

    rows_sel = cfg.get("export", "rows_selector", fallback="css:table tbody tr")
    cell_transport_sel = cfg.get("export", "cell_transport_selector", fallback="xpath:.//td[1]")
    cell_plate_sel = cfg.get("export", "cell_plate_selector", fallback="xpath:.//td[6] | .//td[contains(translate(., 'patente','PATENTE'),'PATENTE')]")

    # Filtro de fechas (opcional)
    date_range = (cfg.get("export", "date_range", fallback="").strip() or "").lower()
    filters_button_sel = cfg.get("export", "filters_button_selector", fallback="xpath://button[contains(.,'Filtros')]")
    # Botón que muestra el rango de fechas (ej.: "Hoy", "Última semana", ...)
    date_dropdown_sel = cfg.get(
        "export",
        "date_dropdown_selector",
        fallback="xpath://button[contains(.,'Hoy') or contains(.,'semana') or contains(.,'mes') or contains(.,'año') or contains(.,'ano')]",
    )
    last_week_option_sel = cfg.get(
        "export",
        "date_option_last_week_selector",
        fallback="xpath://*[(self::button or self::div or self::li) and (contains(.,'Última semana') or contains(.,'Ultima semana'))]",
    )
    only_set_filter = cfg.getboolean("export", "only_set_filter", fallback=False)
    pause_after_apply = cfg.getint("export", "pause_after_apply_seconds", fallback=0)
    wait_keypress_after_apply = cfg.getboolean("export", "wait_for_keypress_after_apply", fallback=False)

    driver = build_driver(browser, headless)
    driver.set_page_load_timeout(timeout)
    try:
        # Login
        driver.get(url_login)
        wait_visible(driver, login_user_sel, timeout)
        wait_visible(driver, login_pass_sel, timeout)
        if screenshots:
            os.makedirs(results_dir, exist_ok=True)
            try:
                driver.save_screenshot(os.path.join(results_dir, "01_login_loaded.png"))
            except Exception:
                pass
        u = wait_visible(driver, login_user_sel, per_selector_to)
        p_el = wait_visible(driver, login_pass_sel, per_selector_to)
        u.clear(); u.send_keys(username)
        p_el.clear(); p_el.send_keys(password)
        try:
            wait_visible(driver, login_submit_sel, per_selector_to).click()
        except Exception:
            p_el.send_keys(Keys.ENTER)
        # Confirmar HOME tras login
        try:
            if nav_transportes_link:
                wait_visible(driver, nav_transportes_link, timeout)
            else:
                wait_visible(driver, "css:nav,css:aside,css:[role='navigation']", timeout)
        except Exception:
            pass
        if screenshots:
            try:
                driver.save_screenshot(os.path.join(results_dir, "02_home.png"))
            except Exception:
                pass

        # Ir a transportes
        if url_transports:
            driver.get(url_transports)
        else:
            if nav_transportes_link:
                try:
                    wait_clickable(driver, nav_transportes_link, per_selector_to).click()
                except Exception:
                    pass
        # Esperar ancla visible en Transportes
        try:
            if sync_open_button:
                wait_visible(driver, sync_open_button, timeout)
        except Exception:
            pass
        if screenshots:
            try:
                driver.save_screenshot(os.path.join(results_dir, "03_transports.png"))
            except Exception:
                pass
        # Si se solicitó ampliar el rango de fechas, hacerlo antes de leer filas
        try:
            if date_range in ("ultima_semana", "última_semana", "last_week", "week"):
                # Abrir dropdown de fechas; si no aparece, abrir botón Filtros primero
                try:
                    wait_clickable(driver, date_dropdown_sel, per_selector_to).click()
                except Exception:
                    try:
                        wait_clickable(driver, filters_button_sel, per_selector_to).click()
                        time.sleep(0.2)
                        wait_clickable(driver, date_dropdown_sel, per_selector_to).click()
                    except Exception:
                        pass
                # Elegir "Última semana"
                try:
                    wait_clickable(driver, last_week_option_sel, per_selector_to).click()
                    time.sleep(0.75)
                except Exception:
                    pass
        except Exception:
            # Si algo falla, continuamos con el rango por defecto (Hoy)
            pass
        if only_set_filter:
            print("[OK] Filtro de fechas aplicado; sin exportar filas (only_set_filter=true)")
            if wait_keypress_after_apply:
                try:
                    input("Presiona ENTER para cerrar el navegador...")
                except Exception:
                    pass
            elif pause_after_apply > 0:
                print(f"Esperando {pause_after_apply}s para que puedas ver la pantalla...")
                time.sleep(pause_after_apply)
            return 0
        # Esperar tabla/lista
        time.sleep(0.5)
        rows = wait_all_present(driver, rows_sel, timeout)

        exports: List[Tuple[str, str]] = []  # (transport, plate)
        for r in rows:
            try:
                t_el = None
                try:
                    by_t, loc_t = parse_selector(cell_transport_sel)
                    t_el = r.find_element(by_t, loc_t)
                except Exception:
                    pass
                p_el2 = None
                try:
                    by_p, loc_p = parse_selector(cell_plate_sel)
                    p_el2 = r.find_element(by_p, loc_p)
                except Exception:
                    pass
                rtxt = text(r)
                transport = text(t_el) if t_el else guess_transport(rtxt)
                plate = text(p_el2) if p_el2 else guess_plate(rtxt)
                transport = re.sub(r"\D", "", transport)  # solo dígitos
                if transport:
                    exports.append((transport, plate))
            except Exception:
                continue

        # de-duplicar manteniendo orden
        seen = set()
        dedup: List[Tuple[str, str]] = []
        for t, plate in exports:
            if t in seen:
                continue
            seen.add(t)
            dedup.append((t, plate))

        if not dedup:
            print("[WARN] No se encontraron filas para exportar")
        else:
            out = args.output
            out_dir = os.path.dirname(out)
            if out_dir and not os.path.exists(out_dir):
                os.makedirs(out_dir, exist_ok=True)
            with open(out, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                # sin encabezado; formato: NRO_TRANSPORTE,BOCA,PATENTE
                for t, plate in dedup:
                    w.writerow([t, args.boca, plate or ""])
            print(f"[OK] Escribí {len(dedup)} filas en {out}")
        return 0
    finally:
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
