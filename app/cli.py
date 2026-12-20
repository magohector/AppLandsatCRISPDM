"""Comandos de línea de órdenes: flask --app wsgi crear-admin."""
from __future__ import annotations

import click

from .auth_jwt import create_or_update_admin


def register_cli(app) -> None:
    @app.cli.command("crear-admin")
    @click.option("--email", required=True, help="Correo del administrador")
    @click.option("--nombre", default=None, help="Nombre visible")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True,
                  help="Contraseña (mínimo 10 caracteres); si se omite se pide de forma oculta")
    def crear_admin(email, nombre, password):
        try:
            user, created = create_or_update_admin(email, password, nombre)
        except ValueError as exc:
            raise click.ClickException(str(exc))
        click.echo(f"Administrador {'creado' if created else 'actualizado'}: {user.email}")
