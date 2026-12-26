#!/usr/bin/env python3
"""End-to-end check of the l2items web as a user sees it: invented demo data, local server, headless Firefox.

Seeds the demo in a temp dir (never data/), serves it on a free loopback port, walks objects -> recipes ->
calculator with assertions and leaves screenshots in OUT for a person or an agent to look at.
Not part of CI (needs Firefox); the HTTP/API side is covered by tests/test_l2items_web.py.

  scripts/dev/l2items_ui_check.py OUT_DIR [--keep-serving]
"""
import argparse
import os
import sys
import tempfile
import threading
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
from browser_check import Browser, BrowserError, run_steps  # noqa: E402
from l2items import demo, web  # noqa: E402

JOURNEY: list[dict[str, Any]] = [
    {"wait_ready": "items:"},
    {"assert": "document.querySelectorAll('[data-testid=characters] button').length === 2"},
    {"assert": "document.querySelector('[data-testid=items-table]').textContent.includes('Mineral de prueba')"},
    {"assert": "document.querySelector('[data-testid=status]').textContent.includes('demostración')"},
    {"shot": "{out}/1-objetos.png"},
    {"type": ["[data-testid=items-search]", "prueba"]},
    {"click": "[data-testid=items-cat] [data-value=material]"},
    {"wait_ready": "items:"},
    {"assert": "!document.querySelector('[data-testid=items-table]').textContent.includes('Adena')"},
    {"shot": "{out}/2-objetos-materiales.png"},
    {"go": "#recipes?c=Demoenano"},
    {"wait_ready": "recipes:"},
    {"assert": "document.querySelectorAll('[data-testid=recipes-list] .rrow').length === 6"},
    {"assert": "document.querySelector('[data-testid=recipe-2]').textContent.includes('aprendida')"},
    {"assert": "!document.querySelector('[data-testid=recipes-book-hint]')"},
    {"assert": "!/\\b(null|undefined|NaN)\\b/.test(document.getElementById('view').textContent)"},
    {"shot": "{out}/3-mis-recetas.png"},
    {"click": "[data-testid=recipe-1]"},
    {"wait_ready": "craft:"},
    {"assert": "document.querySelector('[data-testid=craft-title]').textContent.includes('Espada de prueba')"},
    {"go": "#craft?c=Demoenano&r=1&n=3&mode=successes&x=1"},
    {"wait_ready": "craft:"},
    {"assert": "document.querySelector('[data-testid=craft-n]').value === '3'"},
    {"assert": "document.querySelector('[data-testid=craft-mode] [aria-pressed=true]').dataset.value === 'successes'"},
    {"assert": "document.querySelector('[data-testid=craft-verdict]').textContent.startsWith('Faltan')"},
    {"assert": "!/\\b(null|undefined|NaN)\\b/.test(document.getElementById('view').textContent)"},
    {"shot": "{out}/4-calculadora.png"},
    {"type": ["[data-testid=craft-search]", "escudo"]},
    {"wait": "[data-testid=craft-results] button"},
    {"shot": "{out}/5-buscar-receta.png"},
    {"go": "#items?c=Demoelfa"},
    {"wait_ready": "items:"},
    {"assert": "document.querySelector('[data-testid=char-Demoelfa]').getAttribute('aria-pressed') === 'true'"},
    {"assert": "document.querySelector('[data-testid=items-table]').textContent.includes('Escudo de prueba')"},
    {"assert": "[...document.querySelectorAll('[data-testid=items-table] td')].some((td) => td.textContent === '—')"},
    {"shot": "{out}/6-otro-personaje.png"},
    {"go": "#recipes?c=Demoelfa"},
    {"wait_ready": "recipes:"},
    {"assert": "!!document.querySelector('[data-testid=recipes-book-hint]')"},
    {"shot": "{out}/7-sin-libro.png"},
    {"go": "#loot?c=Demoenano"},
    {"wait_ready": "loot:"},
    {"assert": "document.querySelectorAll('[data-testid=loot-periods] button').length === 2"},
    {"assert": "document.querySelector('[data-testid=loot-table]').textContent.includes('+230.000')"},
    {"assert": "!/\\b(null|undefined|NaN)\\b/.test(document.getElementById('view').textContent)"},
    {"assert": "document.querySelector('[data-testid=loot-table]').textContent.includes('vigilado')"},
    {"shot": "{out}/8-botin-sesion.png"},
    {"click": "[data-testid=loot-kind] [data-value=month]"},
    {"wait_ready": "loot:"},
    {"assert": "location.hash.includes('k=month') && !location.hash.includes('p=')"},
    {"assert": "document.querySelector('[data-testid=loot-table]').textContent.includes('+350.000')"},
    {"shot": "{out}/9-botin-mes.png"},
    {"go": "#items?c=Demoenano"},
    {"wait_ready": "items:"},
    {"assert": "document.querySelector('[data-testid=watch-5005]').getAttribute('aria-pressed') === 'true'"},
    {"click": "[data-testid=watch-5001]"},
    {"wait": "[data-testid=watch-5001][aria-pressed=true]"},
    {"go": "#craft?c=Demoenano&r=3&n=40&mode=attempts&x=1"},
    {"wait_ready": "craft:"},
    {"click": "[data-testid=craft-watch]"},
    {"wait": "[data-testid=craft-watch][aria-pressed=true]"},
    {"go": "#watch?c=Demoenano"},
    {"wait_ready": "watch:"},
    {"assert": "document.querySelector('[data-testid=goal-3]').textContent.includes('Lingote de prueba')"},
    {"assert": "document.querySelector('[data-testid=goal-3] .bar span').style.width.endsWith('%')"},
    {"assert": "document.querySelector('[data-testid=tally-3]').textContent.includes('0 creados, 0/40 gastados')"},
    {"click": "[data-testid=adjust-fail-3]"},
    {"wait_js": "document.querySelector('[data-testid=tally-3]').textContent.includes('0 creados, 1/40 gastados')"},
    {"click": "[data-testid=adjust-undo-3]"},
    {"wait_js": "document.querySelector('[data-testid=tally-3]').textContent.includes('0 creados, 0/40 gastados')"},
    {"assert": "document.querySelectorAll('[data-testid=watch-items] tr').length === 2"},
    {"assert": "!/\\b(null|undefined|NaN)\\b/.test(document.getElementById('view').textContent)"},
    {"shot": "{out}/10-vigilados.png"},
    {"click": "[data-testid=ungoal-3]"},
    {"wait": "[data-testid=empty]"},
    {"click": "[data-testid=unwatch-5001]"},
    {"wait": "[data-testid=watch-items] tbody tr:only-child"},
    {"assert": "!document.querySelector('[data-testid=unwatch-5001]')"},
]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out")
    parser.add_argument("--keep-serving", action="store_true", help="dejar la web demo abierta al terminar")
    parser.add_argument("--width", type=int, default=1400)
    parser.add_argument("--height", type=int, default=900)
    args = parser.parse_args(argv[1:])
    os.makedirs(args.out, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="l2items-demo-") as tmp:
        db, cat = demo.seed(tmp, time.time())
        server = web.make_server(web.App(db, cat), "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}/"
        steps = [{k: (v.replace("{out}", os.path.abspath(args.out)) if isinstance(v, str) else v)
                  for k, v in s.items()} for s in JOURNEY]
        try:
            with Browser(args.width, args.height) as b:
                run_steps(b, base, [{"go": base}] + steps)
        except BrowserError as exc:
            print(f"[ui] FALLO: {exc}", file=sys.stderr)
            return 1
        finally:
            if not args.keep_serving:
                server.shutdown()
        print(f"[ui] OK: {len(JOURNEY)} pasos; capturas en {os.path.abspath(args.out)}")
        if args.keep_serving:
            print(f"[ui] demo en {base} (Ctrl+C para salir)")
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
