"""Запуск пульта мембранного биопринтера 3dbio.

Откройте этот файл в Visual Studio Code и нажмите F5.
Виртуальное окружение не нужно: при первом запуске недостающие библиотеки
(PyQt5, numpy, opencv-python) ставятся в тот Python, которым запущен файл.

Режим запуска меняется константами ниже. Ключи командной строки: --demo — симулятор,
--fullscreen — на весь экран (так запускает ярлык на рабочем столе).
"""

DEMO = False          # True — встроенный симулятор без принтера
FULLSCREEN = False    # True — на весь экран (для сенсорной панели)

# ─────────────────────────────────────────────────────────────────────────
import importlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)           # папка, в которой лежит пульт
PACKAGE = "membrane_ui"


def load_package():
    """Подключить пульт как пакет membrane_ui, как бы ни называлась его папка.

    Модули пульта импортируют друг друга относительно (from . import config), поэтому
    нужен пакет. Раньше имя пакета бралось из имени папки, и если папка называлась
    иначе (клон репозитория, «...-main» из zip GitHub), import не находился.
    """
    import importlib.util
    if PACKAGE in sys.modules:
        return
    spec = importlib.util.spec_from_file_location(
        PACKAGE, os.path.join(HERE, "__init__.py"), submodule_search_locations=[HERE])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = mod
    spec.loader.exec_module(mod)

REQUIRED = {             # модуль для import : пакет для pip
    "PyQt5": "PyQt5",
    "numpy": "numpy",
    "cv2": "opencv-python",     # генератор: нарезка STL-моделей
}


def _missing() -> list:
    out = []
    for mod, pkg in REQUIRED.items():
        try:
            importlib.import_module(mod)
        except ImportError:
            out.append(pkg)
    return out


def ensure_dependencies() -> None:
    need = _missing()
    if not need:
        return
    print(f"Устанавливаю библиотеки: {', '.join(need)} …")
    base = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"]
    for extra in ([], ["--user"]):          # если нет прав на системную папку — ставим пользователю
        if subprocess.call(base + extra + need) == 0:
            break
    importlib.invalidate_caches()
    if _missing():
        import site
        user_site = site.getusersitepackages()
        if user_site not in sys.path:
            sys.path.append(user_site)
    still = _missing()
    if "PyQt5" in still:
        sys.exit("Не удалось установить PyQt5. Выполните в терминале:\n"
                 f'  "{sys.executable}" -m pip install PyQt5 numpy opencv-python')
    if still:
        print(f"Не удалось установить: {', '.join(still)} — без него не будет работать нарезка STL в генераторе.")


if __name__ == "__main__":
    os.chdir(ROOT)
    ensure_dependencies()
    load_package()
    from membrane_ui.app import main

    args = [sys.argv[0]] + [a for a in sys.argv[1:] if a != "--fullscreen"]
    if DEMO and "--demo" not in args:
        args.append("--demo")
    if not FULLSCREEN and "--fullscreen" not in sys.argv:
        args.append("--window")
    sys.exit(main(args))
