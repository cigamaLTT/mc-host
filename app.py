#!/usr/bin/env python3
"""MC Host — bảng điều khiển dựng server Minecraft trên máy (kiểu panel thuê server).

Chạy:  python3 ~/mc-host/app.py   rồi mở http://localhost:8765
Hỗ trợ: Vanilla, Paper, Purpur, Folia, Spigot, Fabric, Quilt, Forge, NeoForge,
Velocity, Waterfall, BungeeCord, Bedrock, jar tuỳ ý, map .zip, modpack Modrinth.
Server game chạy tách khỏi app: tắt app không làm tắt server.
"""
from mchost.web import main

if __name__ == "__main__":
    main()
