"""Punto de entrada de desarrollo: python run.py (http://127.0.0.1:5000).

La app se crea dentro del bloque __main__ para que los procesos 'spawn' de los trabajos
no ejecuten la inicialización (marcado de trabajos huérfanos) al reimportar este archivo.
"""
import socket

from app import create_app

HOST, PORT = "127.0.0.1", 5000


def exigir_puerto_libre(host: str = HOST, port: int = PORT) -> None:
    """Termina si ya hay un servidor en el puerto.

    Windows deja que dos servidores de desarrollo escuchen en el mismo puerto: el antiguo puede seguir
    respondiendo con la configuración de .env que leyó al arrancar (p. ej. sin la clave del mapa).
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        if s.connect_ex((host, port)) == 0:
            raise SystemExit(f"Ya hay un servidor en http://{host}:{port}. Ciérrelo (Ctrl+C en su ventana) y vuelva a "
                             "ejecutar run.py: los cambios de .env solo se leen al arrancar.")


if __name__ == "__main__":
    exigir_puerto_libre()  # antes de create_app(), que marca como huérfanos los trabajos en curso
    app = create_app()
    app.run(host=HOST, port=PORT, debug=app.config["DEBUG"], use_reloader=False)
