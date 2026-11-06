"""Punto de entrada: sin argumentos (o con `--gui` o enlaces `linvideo:`), la ventana;
con argumentos, la consola."""

import sys


def wants_window(args: list[str]) -> bool:
    if not args:
        return True
    if args[0] == "--gui":
        return True
    return all(a.lower().startswith("linvideo:") for a in args)


def main() -> int:
    args = sys.argv[1:]
    if not wants_window(args):
        from . import cli
        return cli.main(args)
    try:
        from .ui.app import run
    except (ImportError, ValueError) as error:
        print(f"No se puede abrir la ventana: {error}\n"
              "Faltan las bibliotecas de GTK 4 y libadwaita "
              "(sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1).\n"
              "El modo consola sigue disponible: linvideo --help", file=sys.stderr)
        return 2
    urls = [a for a in args if a != "--gui"]
    return run(urls)


if __name__ == "__main__":
    sys.exit(main())
