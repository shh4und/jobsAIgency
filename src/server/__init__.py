"""Servidor HTTP + WebSocket local para a interface desktop Tauri."""

from src.server.app import create_app, run_server

__all__ = ["create_app", "run_server"]
