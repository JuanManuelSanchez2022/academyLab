#!/usr/bin/env python3
"""
CLI script to create the first admin user for academyLab.
This script must be run before any other admin operations.
Usage: python -m web.scripts.create_admin --email admin@example.com --name "Admin User" --password "SecurePass123!"
"""

import argparse
import sys
from pathlib import Path

# Add web to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from auth_service import create_admin_user, initialize
from auth_store import initialize as init_store


def main():
    parser = argparse.ArgumentParser(
        description="Crear el primer usuario administrador de academyLab",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ejemplos:
  python -m web.scripts.create_admin --email admin@academylab.local --name "Administrador" --password "MiPass123!"
  python -m web.scripts.create_admin --email admin@academylab.local --name "Administrador"  # password interactivo
        """,
    )
    parser.add_argument("--email", required=True, help="Correo electrónico del administrador")
    parser.add_argument("--name", required=True, help="Nombre completo del administrador")
    parser.add_argument("--password", help="Contraseña (si se omite, se solicita interactivamente)")
    parser.add_argument("--db-path", help="Ruta personalizada para identity.sqlite3")

    args = parser.parse_args()

    # Validate email format
    if "@" not in args.email or "." not in args.email.split("@")[-1]:
        print("ERROR: Formato de correo inválido.", file=sys.stderr)
        sys.exit(1)

    # Validate name
    if not args.name.strip():
        print("ERROR: El nombre no puede estar vacío.", file=sys.stderr)
        sys.exit(1)

    # Get password if not provided
    password = args.password
    if not password:
        import getpass
        password = getpass.getpass("Contraseña (mín. 12 chars, mayúscula, minúscula, número, símbolo): ")
        confirm = getpass.getpass("Confirmar contraseña: ")
        if password != confirm:
            print("ERROR: Las contraseñas no coinciden.", file=sys.stderr)
            sys.exit(1)

    # Initialize database
    try:
        init_store()
        initialize()
    except Exception as e:
        print(f"ERROR inicializando base de datos: {e}", file=sys.stderr)
        sys.exit(1)

    # Create admin user
    try:
        result = create_admin_user(args.email.strip().lower(), args.name.strip(), password)
        print(f"✓ Administrador creado exitosamente")
        print(f"  ID: {result['user_id']}")
        print(f"  Email: {result['email']}")
        print(f"  Nombre: {result['full_name']}")
        print(f"  Rol: {result['role']}")
        print(f"  Verificado: {result['email_verified']}")
        sys.exit(0)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"ERROR inesperado: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()