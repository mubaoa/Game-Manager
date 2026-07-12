#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Game Manager Panel - Application Management Tool
游戏服务器管理面板
目标部署环境: Ubuntu 22.04+
"""

import json
import os
import shutil
import sys
import time
import shlex
import threading
import subprocess
import signal
import logging
from pathlib import Path
from datetime import datetime

from flask import Flask, jsonify, request, send_from_directory, Response
import psutil

# ==================== 日志配置 ====================
LOG_DIR = Path('/var/log/game-manager')
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler(LOG_DIR / 'manager.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('game-manager')

# ==================== Flask 应用 ====================
app = Flask(__name__, static_folder='public', static_url_path='')

BASE_DIR = Path(__file__).parent
DATA_DIR = Path('/var/lib/game-manager')
DATA_DIR.mkdir(parents=True, exist_ok=True)
GAMES_DIR = DATA_DIR / 'games'
GAMES_DIR.mkdir(parents=True, exist_ok=True)
DATA_FILE = DATA_DIR / 'games_data.json'
SETTINGS_FILE = DATA_DIR / 'settings.json'
DOWNLOAD_STATUS_FILE = DATA_DIR / 'download_status.json'

# 也兼容本地开发环境
if not DATA_FILE.exists() and (BASE_DIR / 'games_data.json').exists():
    import shutil
    shutil.copy(BASE_DIR / 'games_data.json', DATA_FILE)

# ==================== 设置存储 ====================

def load_settings():
    try:
        if SETTINGS_FILE.exists():
            return json.loads(SETTINGS_FILE.read_text('utf-8'))
    except Exception:
        pass
    return {"lang": "zh", "steamUser": "", "steamPass": ""}

def save_settings(settings):
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(settings, indent=2, ensure_ascii=False), 'utf-8')
    except Exception as e:
        logger.error(f"Failed to save settings: {e}")

# ==================== 数据存储 ====================

def load_games():
    try:
        if DATA_FILE.exists():
            games = json.loads(DATA_FILE.read_text('utf-8'))
            changed = False
            for game in games:
                if game.get('downloading'):
                    game['downloading'] = False
                    changed = True
                if game.get('status') == 'restarting':
                    game['status'] = 'stopped'
                    game['pid'] = None
                    game['cpu'] = 0
                    game['memory'] = 0
                    game['uptime'] = 0
                    changed = True
            if changed:
                save_games(games)
            return games
    except Exception as e:
        logger.error(f"Failed to load games: {e}")
    return []

def save_games(games):
    try:
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        DATA_FILE.write_text(json.dumps(games, indent=2, ensure_ascii=False), 'utf-8')
    except Exception as e:
        logger.error(f"Failed to save games: {e}")

# ==================== 游戏预设库 (含 SteamCMD AppID) ====================

GAME_PRESETS = [
    {
        "name": "Minecraft Java 版服务器",
        "icon": "🟫", "category": "Sandbox",
        "exePath": "/usr/bin/java",
        "args": "-Xmx2G -Xms1G -jar server.jar nogui",
        "workDir": "/var/lib/game-manager/games/minecraft",
        "description": "原版 Minecraft Java 服务器，需手动下载 server.jar",
        "steamAppId": None,
        "configFiles": ["server.properties"]
    },
    {
        "name": "Minecraft 基岩版服务器",
        "icon": "⛏️", "category": "Sandbox",
        "exePath": "/var/lib/game-manager/games/minecraft-bedrock/bedrock_server",
        "args": "",
        "workDir": "/var/lib/game-manager/games/minecraft-bedrock",
        "description": "Minecraft 基岩版 (Bedrock) 专用服务器",
        "steamAppId": None,
        "configFiles": ["server.properties"]
    },
    {
        "name": "Minecraft PaperMC 服务器",
        "icon": "📄", "category": "Sandbox",
        "exePath": "/usr/bin/java",
        "args": "-Xmx4G -Xms2G -jar paper.jar nogui",
        "workDir": "/var/lib/game-manager/games/papermc",
        "description": "PaperMC 高性能 Minecraft 服务端，支持插件",
        "steamAppId": None,
        "configFiles": ["server.properties", "bukkit.yml", "spigot.yml", "paper.yml"]
    },
    {
        "name": "Minecraft Forge 服务器",
        "icon": "🔨", "category": "Sandbox",
        "exePath": "/usr/bin/java",
        "args": "-Xmx4G -Xms2G -jar forge-server.jar nogui",
        "workDir": "/var/lib/game-manager/games/forge",
        "description": "Minecraft Forge 模组服务器",
        "steamAppId": None,
        "configFiles": ["server.properties"]
    },
    {
        "name": "Minecraft Fabric 服务器",
        "icon": "🧵", "category": "Sandbox",
        "exePath": "/usr/bin/java",
        "args": "-Xmx4G -Xms2G -jar fabric-server-launch.jar nogui",
        "workDir": "/var/lib/game-manager/games/fabric",
        "description": "Minecraft Fabric 轻量模组服务器",
        "steamAppId": None,
        "configFiles": ["server.properties"]
    },
    {
        "name": "CS2 独立服务器",
        "icon": "🎯", "category": "FPS",
        "exePath": "/var/lib/game-manager/games/cs2/game/bin/linuxsteamrt64/cs2",
        "args": "-dedicated +map de_dust2 +game_type 0 +game_mode 1 +sv_setsteamaccount YOUR_GSLT_TOKEN",
        "workDir": "/var/lib/game-manager/games/cs2",
        "description": "Counter-Strike 2 独立服务器，需 SteamCMD 安装",
        "steamAppId": "730",
        "configFiles": ["game/csgo/cfg/server.cfg"]
    },
    {
        "name": "CS:GO 服务器",
        "icon": "🔫", "category": "FPS",
        "exePath": "/var/lib/game-manager/games/csgo/srcds_run",
        "args": "-game csgo -console -usercon +game_type 0 +game_mode 1 +mapgroup mg_active +map de_dust2",
        "workDir": "/var/lib/game-manager/games/csgo",
        "description": "CS:GO 经典服务器，需 SteamCMD 安装",
        "steamAppId": "740",
        "configFiles": ["csgo/cfg/server.cfg"]
    },
    {
        "name": "Team Fortress 2 服务器",
        "icon": "🎩", "category": "FPS",
        "exePath": "/var/lib/game-manager/games/tf2/srcds_run",
        "args": "-game tf -console +map ctf_2fort +maxplayers 24",
        "workDir": "/var/lib/game-manager/games/tf2",
        "description": "军团要塞 2 专用服务器",
        "steamAppId": "232250",
        "configFiles": ["tf/cfg/server.cfg"]
    },
    {
        "name": "Left 4 Dead 2 服务器",
        "icon": "🧟", "category": "FPS",
        "exePath": "/var/lib/game-manager/games/l4d2/srcds_run",
        "args": "-game left4dead2 -console +map c1m1_hotel +maxplayers 8",
        "workDir": "/var/lib/game-manager/games/l4d2",
        "description": "求生之路 2 合作/对抗服务器",
        "steamAppId": "222860",
        "configFiles": ["left4dead2/cfg/server.cfg"]
    },
    {
        "name": "Garry's Mod 服务器",
        "icon": "🔧", "category": "Sandbox",
        "exePath": "/var/lib/game-manager/games/gmod/srcds_run",
        "args": "-game garrysmod -console +gamemode sandbox +map gm_construct +maxplayers 16",
        "workDir": "/var/lib/game-manager/games/gmod",
        "description": "GMod 沙盒模式服务器，需 SteamCMD 安装",
        "steamAppId": "4020",
        "configFiles": ["garrysmod/cfg/server.cfg"]
    },
    {
        "name": "Rust 服务器",
        "icon": "🦀", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/rust/RustDedicated",
        "args": "-batchmode +server.port 28015 +server.level \"Procedural Map\" +server.seed 1234 +server.maxplayers 100",
        "workDir": "/var/lib/game-manager/games/rust",
        "description": "Rust 生存游戏专用服务器",
        "steamAppId": "258550",
        "configFiles": ["server/my_server_identity/cfg/server.cfg"]
    },
    {
        "name": "7 Days to Die 服务器",
        "icon": "🧟", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/7dtd/7DaysToDieServer.x86_64",
        "args": "-logfile /var/lib/game-manager/games/7dtd/logs/output.log -configfile=/var/lib/game-manager/games/7dtd/serverconfig.xml",
        "workDir": "/var/lib/game-manager/games/7dtd",
        "description": "七日杀僵尸生存服务器",
        "steamAppId": "294420",
        "configFiles": ["serverconfig.xml"]
    },
    {
        "name": "方舟: 生存进化",
        "icon": "🦖", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/ark/ShooterGame/Binaries/Linux/ShooterGameServer",
        "args": "TheIsland?SessionName=MyServer?MaxPlayers=70?Port=7777?QueryPort=27015 -server -log",
        "workDir": "/var/lib/game-manager/games/ark",
        "description": "方舟生存进化服务器，需 SteamCMD 安装",
        "steamAppId": "376030",
        "configFiles": ["ShooterGame/Saved/Config/LinuxServer/GameUserSettings.ini", "ShooterGame/Saved/Config/LinuxServer/Game.ini"]
    },
    {
        "name": "英灵神殿 (Valheim) 服务器",
        "icon": "⚔️", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/valheim/valheim_server.x86_64",
        "args": "-name \"MyServer\" -world \"Dedicated\" -port 2456 -password \"changeme\" -public 1",
        "workDir": "/var/lib/game-manager/games/valheim",
        "description": "英灵神殿维京生存服务器",
        "steamAppId": "896660",
        "configFiles": []
    },
    {
        "name": "幻兽帕鲁 (Palworld) 服务器",
        "icon": "🦙", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/palworld/PalServer.sh",
        "args": "-port=8211 -players=32 -useperfthreads -NoAsyncLoadingThread -UseMultithreadForDS",
        "workDir": "/var/lib/game-manager/games/palworld",
        "description": "幻兽帕鲁 Palworld 专用服务器",
        "steamAppId": "2394010",
        "configFiles": ["Pal/Saved/Config/LinuxServer/PalWorldSettings.ini"]
    },
    {
        "name": "森林 (The Forest) 服务器",
        "icon": "🌲", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/theforest/TheForestDedicatedServer.exe",
        "args": "-batchmode -nographics -serverip 0.0.0.0 -serverport 27000 -serversteamport 27015",
        "workDir": "/var/lib/game-manager/games/theforest",
        "description": "森林恐怖生存服务器 (需 Wine)",
        "steamAppId": "556450",
        "configFiles": []
    },
    {
        "name": "森林之子 (Sons of the Forest)",
        "icon": "🏝️", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/sotf/SonsOfTheForestDS.exe",
        "args": "-batchmode -nographics -dedicatedserver.maxplayers 8",
        "workDir": "/var/lib/game-manager/games/sotf",
        "description": "森林之子专用服务器 (需 Wine)",
        "steamAppId": "2465200",
        "configFiles": []
    },
    {
        "name": "泰拉瑞亚 (Terraria) 服务器",
        "icon": "⛏️", "category": "Sandbox",
        "exePath": "/var/lib/game-manager/games/terraria/TerrariaServer.bin.x86_64",
        "args": "-world /var/lib/game-manager/games/terraria/worlds/world1.wld -port 7777 -maxplayers 16 -password \"\"",
        "workDir": "/var/lib/game-manager/games/terraria",
        "description": "泰拉瑞亚 2D 沙盒冒险服务器",
        "steamAppId": None,
        "configFiles": ["serverconfig.txt"]
    },
    {
        "name": "星界边境 (Starbound) 服务器",
        "icon": "🚀", "category": "Sandbox",
        "exePath": "/var/lib/game-manager/games/starbound/linux/starbound_server",
        "args": "",
        "workDir": "/var/lib/game-manager/games/starbound",
        "description": "星界边境太空沙盒服务器",
        "steamAppId": "533830",
        "configFiles": []
    },
    {
        "name": "异星工厂 (Factorio) 服务器",
        "icon": "⚙️", "category": "Strategy",
        "exePath": "/var/lib/game-manager/games/factorio/bin/x64/factorio",
        "args": "--start-server /var/lib/game-manager/games/factorio/saves/my-save.zip --server-settings /var/lib/game-manager/games/factorio/data/server-settings.json",
        "workDir": "/var/lib/game-manager/games/factorio",
        "description": "异星工厂自动化策略服务器",
        "steamAppId": None,
        "configFiles": ["data/server-settings.json"]
    },
    {
        "name": "幸福工厂 (Satisfactory) 服务器",
        "icon": "🏭", "category": "Strategy",
        "exePath": "/var/lib/game-manager/games/satisfactory/FactoryServer.sh",
        "args": "-ServerQueryPort=15777 -BeaconPort=15000 -Port=7777 -multihome=0.0.0.0",
        "workDir": "/var/lib/game-manager/games/satisfactory",
        "description": "幸福工厂 3D 工厂建设服务器",
        "steamAppId": "1690800",
        "configFiles": []
    },
    {
        "name": "Unturned 服务器",
        "icon": "🎒", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/unturned/Unturned_Headless.x86_64",
        "args": "-batchmode -nographics +secureserver/MyServer",
        "workDir": "/var/lib/game-manager/games/unturned",
        "description": "Unturned 僵尸生存服务器",
        "steamAppId": "1110390",
        "configFiles": []
    },
    {
        "name": "DayZ 服务器",
        "icon": "💀", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/dayz/DayZServer",
        "args": "-config=serverDZ.cfg -port=2302 -profiles=/var/lib/game-manager/games/dayz/profiles -dologs -adminlog -freezecheck",
        "workDir": "/var/lib/game-manager/games/dayz",
        "description": "DayZ 硬核生存服务器",
        "steamAppId": "223350",
        "configFiles": ["serverDZ.cfg"]
    },
    {
        "name": "Project Zomboid 服务器",
        "icon": "🧟", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/pz/start-server.sh",
        "args": "-servername MyServer -adminpassword changeme -port 16261",
        "workDir": "/var/lib/game-manager/games/pz",
        "description": "僵尸毁灭工程生存服务器",
        "steamAppId": "380870",
        "configFiles": []
    },
    {
        "name": "ARK: Survival Ascended",
        "icon": "🦕", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/ark-sa/ShooterGame/Binaries/Linux/ArkAscendedServer",
        "args": "TheIsland_WP?SessionName=MyServer?MaxPlayers=70?Port=7777 -server -log",
        "workDir": "/var/lib/game-manager/games/ark-sa",
        "description": "方舟生存飞升 (UE5 重制版) 服务器",
        "steamAppId": "2430930",
        "configFiles": ["ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini"]
    },
    {
        "name": "V Rising 服务器",
        "icon": "🧛", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/vrising/VRisingServer.exe",
        "args": "-batchmode -nographics -address 0.0.0.0 -logFile /var/lib/game-manager/games/vrising/logs/server.log",
        "workDir": "/var/lib/game-manager/games/vrising",
        "description": "吸血鬼崛起服务器 (需 Wine)",
        "steamAppId": "1829350",
        "configFiles": ["VRisingServer_Data/StreamingAssets/Settings/ServerHostSettings.json"]
    },
    {
        "name": "FiveM 服务器",
        "icon": "🚗", "category": "Roleplay",
        "exePath": "/var/lib/game-manager/games/fivem/run.sh",
        "args": "+exec server.cfg +set onesync on +set sv_enforceGameBuild 0",
        "workDir": "/var/lib/game-manager/games/fivem",
        "description": "FiveM GTA V 角色扮演服务器框架",
        "steamAppId": None,
        "configFiles": ["server.cfg"]
    },
    {
        "name": "RedM 服务器",
        "icon": "🐴", "category": "Roleplay",
        "exePath": "/var/lib/game-manager/games/redm/run.sh",
        "args": "+exec server.cfg",
        "workDir": "/var/lib/game-manager/games/redm",
        "description": "RedM Red Dead Redemption 2 角色扮演框架",
        "steamAppId": None,
        "configFiles": ["server.cfg"]
    },
    {
        "name": "SAMP 服务器",
        "icon": "🏙️", "category": "Roleplay",
        "exePath": "/var/lib/game-manager/games/samp/samp03svr",
        "args": "",
        "workDir": "/var/lib/game-manager/games/samp",
        "description": "San Andreas Multiplayer (GTA SA) 服务器",
        "steamAppId": None,
        "configFiles": ["server.cfg"]
    },
    {
        "name": "OpenMP 服务器",
        "icon": "🚘", "category": "Roleplay",
        "exePath": "/var/lib/game-manager/games/openmp/omp-server",
        "args": "",
        "workDir": "/var/lib/game-manager/games/openmp",
        "description": "Open Multiplayer (新一代 GTA SA 多人)",
        "steamAppId": None,
        "configFiles": ["config.json"]
    },
    {
        "name": "Arma 3 服务器",
        "icon": "🎖️", "category": "FPS",
        "exePath": "/var/lib/game-manager/games/arma3/arma3server_x64",
        "args": "-config=server.cfg -port=2302 -name=MyServer -profiles=/var/lib/game-manager/games/arma3/profiles -cfg=basic.cfg",
        "workDir": "/var/lib/game-manager/games/arma3",
        "description": "武装突袭 3 军事模拟服务器",
        "steamAppId": "233780",
        "configFiles": ["server.cfg", "basic.cfg"]
    },
    {
        "name": "Squad 服务器",
        "icon": "🪖", "category": "FPS",
        "exePath": "/var/lib/game-manager/games/squad/SquadGameServer.sh",
        "args": "Port=7787 QueryPort=27165 FIXEDMAXPLAYERS=80 RANDOM=NONE",
        "workDir": "/var/lib/game-manager/games/squad",
        "description": "战术小队军事射击服务器",
        "steamAppId": "403240",
        "configFiles": ["SquadGame/ServerConfig/Admins.cfg"]
    },
    {
        "name": "Quake III Arena 服务器",
        "icon": "💥", "category": "FPS",
        "exePath": "/var/lib/game-manager/games/quake3/ioq3ded.x86_64",
        "args": "+set dedicated 2 +set sv_hostname \"My Quake Server\" +map q3dm17",
        "workDir": "/var/lib/game-manager/games/quake3",
        "description": "雷神之锤 3 竞技场服务器 (ioquake3)",
        "steamAppId": None,
        "configFiles": []
    },
    {
        "name": "OpenTTD 服务器",
        "icon": "🚂", "category": "Strategy",
        "exePath": "/var/lib/game-manager/games/openttd/openttd",
        "args": "-D -c /var/lib/game-manager/games/openttd/openttd.cfg",
        "workDir": "/var/lib/game-manager/games/openttd",
        "description": "运输大亨开源版服务器",
        "steamAppId": None,
        "configFiles": ["openttd.cfg"]
    },
    {
        "name": "Don't Starve Together 服务器",
        "icon": "🕯️", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/dst/bin/dontstarve_dedicated_server_nullrenderer_x64",
        "args": "-cluster MyDediServer -shard Master",
        "workDir": "/var/lib/game-manager/games/dst",
        "description": "饥荒联机版专用服务器",
        "steamAppId": "343050",
        "configFiles": ["cluster.ini"]
    },
    {
        "name": "Assetto Corsa 服务器",
        "icon": "🏎️", "category": "Strategy",
        "exePath": "/var/lib/game-manager/games/ac/acServer",
        "args": "-c \"cfg/server_cfg.ini\" -e \"cfg/entry_list.ini\"",
        "workDir": "/var/lib/game-manager/games/ac",
        "description": "神力科莎赛车模拟服务器",
        "steamAppId": "302550",
        "configFiles": ["cfg/server_cfg.ini"]
    },
    {
        "name": "BeamMP 服务器",
        "icon": "🚛", "category": "Sandbox",
        "exePath": "/var/lib/game-manager/games/beammp/BeamMP-Server",
        "args": "",
        "workDir": "/var/lib/game-manager/games/beammp",
        "description": "BeamNG.drive 多人联机服务器",
        "steamAppId": None,
        "configFiles": ["ServerConfig.toml"]
    },
    {
        "name": "Enshrouded 服务器",
        "icon": "🔥", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/enshrouded/enshrouded_server.exe",
        "args": "",
        "workDir": "/var/lib/game-manager/games/enshrouded",
        "description": "雾锁王国生存服务器 (需 Wine)",
        "steamAppId": "2278520",
        "configFiles": []
    },
    {
        "name": "Soulmask 服务器",
        "icon": "🎭", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/soulmask/SoulmaskServer.sh",
        "args": "-SteamServerName=\"MyServer\" -MaxPlayers=50 -Port=7777 -QueryPort=27015",
        "workDir": "/var/lib/game-manager/games/soulmask",
        "description": "灵魂面罩生存服务器",
        "steamAppId": "3017310",
        "configFiles": []
    },
    {
        "name": "Abiotic Factor 服务器",
        "icon": "🔬", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/abiotic/AbioticFactorServer.exe",
        "args": "-batchmode -nographics -log",
        "workDir": "/var/lib/game-manager/games/abiotic",
        "description": "非生物因素科研生存服务器 (需 Wine)",
        "steamAppId": "2851950",
        "configFiles": []
    },
    {
        "name": "SCUM 服务器",
        "icon": "🧟", "category": "Survival",
        "exePath": "/var/lib/game-manager/games/scum/SCUMServer.exe",
        "args": "-batchmode -nographics -dedicatedserver",
        "workDir": "/var/lib/game-manager/games/scum",
        "description": "SCUM 专用服务器，需 SteamCMD 安装",
        "steamAppId": "513710",
        "configFiles": ["ServerSettings.json", "ServerGame.ini"]
    },
    {
        "name": "自定义 (手动填写)",
        "icon": "🎮", "category": "Uncategorized",
        "exePath": "", "args": "", "workDir": "/var/lib/game-manager/games",
        "description": "手动填写所有参数，适用于任意游戏服务器",
        "steamAppId": None, "configFiles": []
    },
]

def get_default_games():
    games = load_games()
    if not games:
        defaults = [
            {
                "id": 1, "name": "Minecraft Java 版服务器",
                "exePath": "/usr/bin/java",
                "args": "-Xmx2G -Xms1G -jar /var/lib/game-manager/games/minecraft/server.jar nogui",
                "status": "stopped", "pid": None, "icon": "🟫",
                "category": "Sandbox", "lastStarted": None,
                "cpu": 0, "memory": 0, "uptime": 0,
                "autoRestart": False, "workDir": "/var/lib/game-manager/games/minecraft",
                "steamAppId": None, "downloading": False
            },
            {
                "id": 2, "name": "CS2 独立服务器",
                "exePath": "/var/lib/game-manager/games/cs2/game/bin/linuxsteamrt64/cs2",
                "args": "-dedicated +map de_dust2 +game_type 0 +game_mode 1",
                "status": "stopped", "pid": None, "icon": "🎯",
                "category": "FPS", "lastStarted": None,
                "cpu": 0, "memory": 0, "uptime": 0,
                "autoRestart": False, "workDir": "/var/lib/game-manager/games/cs2",
                "steamAppId": "730", "downloading": False
            },
            {
                "id": 3, "name": "泰拉瑞亚服务器",
                "exePath": "/var/lib/game-manager/games/terraria/TerrariaServer.bin.x86_64",
                "args": "-world /var/lib/game-manager/games/terraria/worlds/world1.wld -port 7777",
                "status": "stopped", "pid": None, "icon": "⛏️",
                "category": "Sandbox", "lastStarted": None,
                "cpu": 0, "memory": 0, "uptime": 0,
                "autoRestart": False, "workDir": "/var/lib/game-manager/games/terraria",
                "steamAppId": None, "downloading": False
            },
            {
                "id": 4, "name": "幻兽帕鲁服务器",
                "exePath": "/var/lib/game-manager/games/palworld/PalServer.sh",
                "args": "-port=8211 -players=32 -useperfthreads -NoAsyncLoadingThread -UseMultithreadForDS",
                "status": "stopped", "pid": None, "icon": "🦙",
                "category": "Survival", "lastStarted": None,
                "cpu": 0, "memory": 0, "uptime": 0,
                "autoRestart": False, "workDir": "/var/lib/game-manager/games/palworld",
                "steamAppId": "2394010", "downloading": False
            },
            {
                "id": 5, "name": "Rust 服务器",
                "exePath": "/var/lib/game-manager/games/rust/RustDedicated",
                "args": "-batchmode +server.port 28015 +server.level \"Procedural Map\" +server.maxplayers 100",
                "status": "stopped", "pid": None, "icon": "🦀",
                "category": "Survival", "lastStarted": None,
                "cpu": 0, "memory": 0, "uptime": 0,
                "autoRestart": False, "workDir": "/var/lib/game-manager/games/rust",
                "steamAppId": "258550", "downloading": False
            },
            {
                "id": 6, "name": "英灵神殿服务器",
                "exePath": "/var/lib/game-manager/games/valheim/valheim_server.x86_64",
                "args": "-name \"MyServer\" -world \"Dedicated\" -port 2456 -public 1",
                "status": "stopped", "pid": None, "icon": "⚔️",
                "category": "Survival", "lastStarted": None,
                "cpu": 0, "memory": 0, "uptime": 0,
                "autoRestart": False, "workDir": "/var/lib/game-manager/games/valheim",
                "steamAppId": "896660", "downloading": False
            },
        ]
        save_games(defaults)
        logger.info("Initialized default games configuration")
        return defaults
    return games

# ==================== 进程管理 ====================
running_processes = {}
process_lock = threading.Lock()

def update_process_stats(game_id):
    proc_info = running_processes.get(game_id)
    if not proc_info or not proc_info.get('pid'):
        return {'cpu': 0, 'memory': 0, 'uptime': 0}
    pid = proc_info['pid']
    try:
        p = psutil.Process(pid)
        # 先检查进程是否存活，避免对僵尸/死进程调用可能阻塞的方法
        if not p.is_running() or p.status() == psutil.STATUS_ZOMBIE:
            raise psutil.NoSuchProcess(pid)
        # 使用非阻塞方式获取 CPU（不传 interval 或传 0）
        try:
            cpu = round(p.cpu_percent(interval=0), 2)
        except Exception:
            cpu = 0
        try:
            mem_info = p.memory_info()
            memory = round(mem_info.rss / (1024 * 1024), 2)
        except Exception:
            memory = 0
        uptime = int(time.time() - proc_info['startedAt'])
        return {'cpu': cpu, 'memory': memory, 'uptime': uptime}
    except (psutil.NoSuchProcess, psutil.AccessDenied, ProcessLookupError):
        pass
    except Exception:
        # 捕获所有异常，防止任何意外导致线程卡死
        pass
    with process_lock:
        running_processes.pop(game_id, None)
    return {'cpu': 0, 'memory': 0, 'uptime': 0}

def kill_process_tree(pid):
    """杀死进程树，带超时保护，防止卡死"""
    try:
        try:
            parent = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return

        # 检查进程状态，跳过已死或僵尸进程
        try:
            if parent.status() == psutil.STATUS_ZOMBIE:
                logger.info(f"Process PID={pid} is zombie, skipping kill")
                return
        except psutil.NoSuchProcess:
            return
        except Exception:
            pass

        # 获取子进程（带保护）
        try:
            children = parent.children(recursive=True)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            children = []

        # 先尝试优雅终止
        for child in children:
            try:
                child.terminate()
            except Exception:
                pass
        try:
            parent.terminate()
        except Exception:
            pass

        # 等待进程结束（最多 5 秒）
        gone, alive = psutil.wait_procs(children + [parent], timeout=5)
        for p in alive:
            try:
                logger.warning(f"Force killing process PID={p.pid}")
                p.kill()
            except Exception:
                pass
    except psutil.NoSuchProcess:
        pass
    except Exception as e:
        logger.error(f"Error killing process tree (PID={pid}): {e}")

def _find_child_process(parent_pid):
    """查找父进程的子进程（用于处理 fork 后父进程退出的情况）
    
    策略：
    1. 先尝试通过父子关系找（psutil children）
    2. 如果找不到，通过可执行文件路径全局搜索同名进程
    """
    parent_exe = None
    try:
        parent = psutil.Process(parent_pid)
        parent_exe = parent.exe()
    except Exception:
        pass
    
    # 策略1：通过 psutil 父子关系查找
    try:
        parent = psutil.Process(parent_pid)
        children = parent.children(recursive=True)
        if children:
            for child in children:
                try:
                    if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                        return child
                except Exception:
                    continue
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    
    # 策略2：进程已被 init 收养，通过可执行文件路径全局搜索
    # DayZ 等游戏 fork 后父进程退出，子进程被 init 接管，不再是父子关系
    if parent_exe:
        try:
            for proc in psutil.process_iter(['pid', 'exe', 'status']):
                try:
                    if proc.info['exe'] == parent_exe and proc.info['status'] != psutil.STATUS_ZOMBIE:
                        if proc.pid != parent_pid:
                            return proc
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except Exception:
            pass
    
    return None

def start_game_process(game):
    game_id = game['id']
    exe_path = game['exePath']
    args_str = game.get('args', '')
    work_dir = game.get('workDir', '/opt')
    try:
        cmd = [exe_path]
        if args_str:
            try:
                cmd += shlex.split(args_str)
            except ValueError:
                cmd += args_str.split()
        logger.info(f"Starting game [{game_id}] {game['name']}: {' '.join(cmd)}")
        logger.info(f"Working directory: {work_dir}")

        # 将进程输出写入日志文件，方便排查崩溃原因
        game_log_dir = DATA_DIR / 'game_logs'
        game_log_dir.mkdir(parents=True, exist_ok=True)
        game_log_path = game_log_dir / f'game_{game_id}.log'
        log_fp = open(str(game_log_path), 'a')
        log_fp.write(f"\n{'='*60}\n")
        log_fp.write(f"[{datetime.now().isoformat()}] Starting: {' '.join(cmd)}\n")
        log_fp.write(f"Working directory: {work_dir}\n")
        log_fp.write(f"{'='*60}\n")
        log_fp.flush()

        proc = subprocess.Popen(
            cmd,
            stdout=log_fp, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            cwd=work_dir,
            start_new_session=True
        )
        
        # 立即更新状态为 running，不要等 monitor 线程
        start_time = time.time()
        with process_lock:
            running_processes[game_id] = {
                'pid': proc.pid, 'startedAt': start_time,
                'autoRestart': game.get('autoRestart', False),
                'logFp': log_fp  # 保存文件句柄引用，避免被 GC
            }
        
        # 立即持久化 running 状态到 games_data.json
        games = load_games()
        g = next((g for g in games if g['id'] == game_id), None)
        if g:
            g['status'] = 'running'
            g['pid'] = proc.pid
            g['lastStarted'] = datetime.now().isoformat()
            save_games(games)
        
        def monitor():
            # 等待进程结束（阻塞）
            try:
                exit_code = proc.wait()
            except Exception as e:
                logger.error(f"Game [{game_id}] wait() error: {e}")
                exit_code = -255
            
            elapsed = time.time() - start_time
            log_fp.write(f"\n[{datetime.now().isoformat()}] Process (PID={proc.pid}) exited with code {exit_code} after {elapsed:.0f}s\n")
            log_fp.flush()
            logger.info(f"Game [{game_id}] {game['name']} exited with code {exit_code} (ran {elapsed:.0f}s)")

            # 关闭日志文件
            try:
                log_fp.write(f"[{datetime.now().isoformat()}] ========== Process ended ==========\n\n")
                log_fp.close()
            except Exception:
                pass

            # 最终清理
            games = load_games()
            g = next((g for g in games if g['id'] == game_id), None)
            if g:
                g['status'] = 'stopped'; g['pid'] = None
                g['cpu'] = 0; g['memory'] = 0; g['uptime'] = 0
                with process_lock:
                    info = running_processes.get(game_id)
                    if info and info.get('autoRestart'):
                        logger.info(f"Auto-restarting game [{game_id}] {game['name']}")
                        g['status'] = 'restarting'; save_games(games)
                        time.sleep(3); start_game_process(g); return
                save_games(games)
            with process_lock:
                running_processes.pop(game_id, None)
        threading.Thread(target=monitor, daemon=True).start()
        return True
    except FileNotFoundError:
        logger.error(f"Executable not found for game [{game_id}]: {exe_path}")
        return False
    except PermissionError:
        logger.error(f"Permission denied for game [{game_id}]: {exe_path}")
        return False
    except Exception as e:
        logger.error(f"Failed to start game [{game_id}]: {e}")
        return False

# ==================== SteamCMD 下载管理 ====================

download_tasks = {}
download_lock = threading.Lock()

# stdin 管道管理：task_id -> subprocess.Popen
stdin_pipes = {}
stdin_lock = threading.Lock()

LOG_DIR_PATH = DATA_DIR / 'logs'
LOG_DIR_PATH.mkdir(parents=True, exist_ok=True)

def get_log_path(task_id):
    """获取任务日志文件路径"""
    return LOG_DIR_PATH / f'{task_id}.log'

def append_log(task_id, line):
    """追加一行日志"""
    try:
        log_path = get_log_path(task_id)
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass

def read_log_tail(task_id, offset=0):
    """从指定偏移读取日志尾部"""
    log_path = get_log_path(task_id)
    if not log_path.exists():
        return {'offset': 0, 'lines': []}
    try:
        with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
            f.seek(offset)
            content = f.read()
            new_offset = f.tell()
        lines = content.split('\n')
        # 去掉末尾空行
        if lines and lines[-1] == '':
            lines = lines[:-1]
        return {'offset': new_offset, 'lines': lines}
    except Exception:
        return {'offset': offset, 'lines': []}

def run_cmd_live(task_id, cmd, timeout=300, interactive=False):
    """运行shell命令并实时写入日志，返回 (returncode, full_output)
    
    interactive=True 时，检测到 Steam Guard 等交互式提示会等待 stdin 输入。
    """
    try:
        stdin_arg = subprocess.PIPE if interactive else subprocess.DEVNULL
        proc = subprocess.Popen(
            cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=stdin_arg, text=True, bufsize=1
        )
        output_lines = []
        start_time = time.time()

        if interactive:
            with stdin_lock:
                stdin_pipes[task_id] = proc

        try:
            while True:
                line = proc.stdout.readline()
                if not line:
                    if proc.poll() is not None:
                        break
                    if time.time() - start_time > timeout:
                        proc.kill()
                        append_log(task_id, "[TIMEOUT] 命令执行超时，已强制终止")
                        return -1, '\n'.join(output_lines)
                    time.sleep(0.1)
                    continue
                line = line.rstrip('\n\r')
                append_log(task_id, line)
                output_lines.append(line)

                # 检测 Steam Guard / 交互式提示
                if interactive and _is_interactive_prompt(line):
                    append_log(task_id, "")
                    append_log(task_id, "⚠️ 需要输入！请在下方输入框中键入内容后按回车。")
                    append_log(task_id, "")
                    # 将 task 标记为等待输入
                    with download_lock:
                        if task_id in download_tasks:
                            download_tasks[task_id]['waitingInput'] = True
                    # 等待 stdin 被写入
                    _wait_for_stdin(task_id, proc, timeout)

        finally:
            if interactive:
                with stdin_lock:
                    stdin_pipes.pop(task_id, None)

        proc.wait()
        return proc.returncode, '\n'.join(output_lines)
    except Exception as e:
        append_log(task_id, f"[ERROR] {str(e)}")
        return -1, str(e)


def _is_interactive_prompt(line):
    """检测是否是交互式提示（Steam Guard 验证码等）"""
    prompt_patterns = [
        'Steam Guard code:',
        'Steam Guard',
        'Please enter',
        'Enter your',
        'Two-factor code:',
        'Verification code:',
    ]
    line_lower = line.lower()
    return any(p.lower() in line_lower for p in prompt_patterns)


def _wait_for_stdin(task_id, proc, timeout):
    """等待 stdin 输入，超时则发送 quit"""
    start = time.time()
    while time.time() - start < timeout:
        if proc.poll() is not None:
            return
        with stdin_lock:
            pipe = stdin_pipes.get(task_id)
            if pipe is not None and hasattr(pipe, '_pending_input'):
                user_input = pipe._pending_input
                delattr(pipe, '_pending_input')
                try:
                    proc.stdin.write(user_input + '\n')
                    proc.stdin.flush()
                    append_log(task_id, f">>> {user_input}")
                except Exception as e:
                    append_log(task_id, f"[STDIN_ERROR] {e}")
                return
        time.sleep(0.5)
    # 超时，发送 quit
    try:
        proc.stdin.write('quit\n')
        proc.stdin.flush()
        append_log(task_id, "[AUTO] 等待输入超时，自动发送 quit")
    except Exception:
        pass


def send_stdin(task_id, text):
    """向指定任务的子进程发送 stdin 输入"""
    with stdin_lock:
        proc = stdin_pipes.get(task_id)
        if proc is None:
            return False, "该任务当前未在等待输入，或已结束"
        if proc.poll() is not None:
            stdin_pipes.pop(task_id, None)
            return False, "该任务已结束"
        # 将待发送的输入存入 proc 对象
        proc._pending_input = text
    return True, None

def run_cmd(cmd, timeout=300):
    """运行shell命令并返回 stdout（旧版兼容）"""
    try:
        result = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return result.returncode, result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        return -1, "Command timed out"
    except Exception as e:
        return -1, str(e)

def install_dependencies():
    """安装 SteamCMD 及必要依赖"""
    task_id = 'deps-install'
    log_path = get_log_path(task_id)
    # 清空旧日志
    log_path.write_text('', 'utf-8')

    def do_install():
        append_log(task_id, "=" * 50)
        append_log(task_id, f"[{datetime.now().strftime('%H:%M:%S')}] 开始安装 SteamCMD 依赖...")
        append_log(task_id, "=" * 50)

        cmds = [
            ("添加 i386 架构支持", "sudo dpkg --add-architecture i386 2>/dev/null; true"),
            ("更新软件包列表", "sudo apt-get update -qq"),
            ("安装 steamcmd 及依赖库", "sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq steamcmd lib32gcc-s1 lib32stdc++6 curl wget tar 2>/dev/null; true"),
        ]

        all_ok = True
        for desc, cmd in cmds:
            append_log(task_id, f"\n--- [{datetime.now().strftime('%H:%M:%S')}] {desc} ---")
            rc, output = run_cmd_live(task_id, cmd, timeout=120)
            if rc != 0:
                all_ok = False

        append_log(task_id, f"\n[{datetime.now().strftime('%H:%M:%S')}] 依赖安装{'完成' if all_ok else '部分完成，请检查上面日志'}")

        # 检查 steamcmd
        rc, out = run_cmd("which steamcmd 2>/dev/null || echo 'not found'", timeout=5)
        if 'not found' not in out:
            append_log(task_id, f"SteamCMD 已安装: {out.strip()}")
        else:
            append_log(task_id, "警告: steamcmd 可能未正确安装，请手动检查")

        with download_lock:
            download_tasks[task_id] = {
                'status': 'completed' if all_ok else 'failed',
                'output': '',
                'exitCode': 0 if all_ok else 1,
                'finishedAt': time.time()
            }

    with download_lock:
        download_tasks[task_id] = {'status': 'running', 'output': '', 'startedAt': time.time()}

    threading.Thread(target=do_install, daemon=True).start()
    return True

def download_game_server(game_id, game_name, work_dir, steam_app_id):
    """通过 SteamCMD 下载游戏服务端"""
    task_id = f'game-{game_id}'
    log_path = get_log_path(task_id)
    log_path.write_text('', 'utf-8')

    settings = load_settings()
    steam_user = settings.get('steamUser', '').strip()
    steam_pass = settings.get('steamPass', '').strip()

    login_modes = [
        {
            'cmd': '+login anonymous',
            'info': '使用匿名登录',
            'interactive': False
        }
    ]
    if steam_user and steam_pass:
        login_modes.append({
            'cmd': f'+login {steam_user} {steam_pass}',
            'info': f'使用 Steam 账号登录: {steam_user}',
            'interactive': True
        })

    def do_download():
        append_log(task_id, "=" * 60)
        append_log(task_id, f"[{datetime.now().strftime('%H:%M:%S')}] 开始下载 {game_name}")
        append_log(task_id, f"  Steam AppID: {steam_app_id}")
        append_log(task_id, f"  安装目录:   {work_dir}")
        append_log(task_id, "=" * 60)

        # 第一步：创建目录并设置权限
        append_log(task_id, f"\n[{datetime.now().strftime('%H:%M:%S')}] 创建目录并设置权限...")
        rc, _ = run_cmd_live(task_id, f"mkdir -p '{work_dir}' && chown -R game-manager:game-manager '{work_dir}' 2>/dev/null || chmod -R 777 '{work_dir}'", timeout=10)

        # 第二步：安装依赖
        append_log(task_id, f"\n[{datetime.now().strftime('%H:%M:%S')}] 检查并安装系统依赖...")
        install_deps_cmds = [
            "sudo dpkg --add-architecture i386 2>/dev/null; true",
            "sudo apt-get update -qq 2>/dev/null; true",
            "sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq lib32gcc-s1 lib32stdc++6 2>/dev/null; true",
        ]
        for cmd in install_deps_cmds:
            run_cmd_live(task_id, cmd, timeout=60)

        # 第三步：SteamCMD 下载
        append_log(task_id, f"\n[{datetime.now().strftime('%H:%M:%S')}] 执行 SteamCMD 下载...")
        success = False
        for idx, mode in enumerate(login_modes):
            steamcmd_cmd = (
                f"steamcmd +force_install_dir '{work_dir}' "
                f"{mode['cmd']} "
                f"+app_update {steam_app_id} validate "
                f"+quit"
            )
            append_log(task_id, f"  登录方式: {mode['info']}")
            append_log(task_id, f"  命令: {steamcmd_cmd}")
            append_log(task_id, "-" * 40)
            rc, _ = run_cmd_live(task_id, steamcmd_cmd, timeout=7200, interactive=mode['interactive'])
            append_log(task_id, "-" * 40)
            if rc == 0:
                success = True
                break
            if idx < len(login_modes) - 1:
                append_log(task_id, f"匿名下载失败，尝试下一个登录方式...")

        if success:
            # 设置可执行权限
            append_log(task_id, f"\n[{datetime.now().strftime('%H:%M:%S')}] 设置可执行权限...")
            run_cmd_live(task_id, f"chmod -R +x '{work_dir}' 2>/dev/null; true", timeout=10)
            append_log(task_id, f"\n[{datetime.now().strftime('%H:%M:%S')}] ✅ 下载完成！")
            # 列出已下载的文件
            append_log(task_id, f"\n已安装的文件列表:")
            rc2, out2 = run_cmd(f"find '{work_dir}' -maxdepth 2 -type f -ls 2>/dev/null | head -30", timeout=10)
            for line in out2.split('\n')[:30]:
                if line.strip():
                    append_log(task_id, f"  {line.strip()}")
        else:
            append_log(task_id, f"\n[{datetime.now().strftime('%H:%M:%S')}] ❌ 下载失败！退出码: {rc}")
            append_log(task_id, "请检查: 1) Steam AppID 是否正确 2) 是否需要登录 Steam 账号 3) 磁盘空间是否充足")

        # 更新下载状态
        with download_lock:
            download_tasks[task_id] = {
                'status': 'completed' if success else 'failed',
                'output': '',
                'exitCode': rc,
                'finishedAt': time.time()
            }

        # 更新游戏状态
        games = load_games()
        g = next((g for g in games if g['id'] == game_id), None)
        if g:
            g['downloading'] = False
            save_games(games)

    # 标记为下载中
    with download_lock:
        download_tasks[task_id] = {'status': 'running', 'output': '', 'startedAt': time.time()}

    # 更新游戏状态
    games = load_games()
    g = next((g for g in games if g['id'] == game_id), None)
    if g:
        g['downloading'] = True
        save_games(games)

    threading.Thread(target=do_download, daemon=True).start()
    return True

# ==================== API 路由 ====================

@app.route('/')
def index():
    return send_from_directory('public', 'index.html')

@app.route('/api/games', methods=['GET'])
def api_get_games():
    games = load_games()
    for game in games:
        if game['status'] == 'running':
            game_id = game['id']
            if game_id in running_processes:
                stats = update_process_stats(game_id)
                game['cpu'] = stats['cpu']
                game['memory'] = stats['memory']
                game['uptime'] = stats['uptime']
            else:
                # running_processes 中没有记录，用 psutil 实际检查 PID 是否还活着
                pid = game.get('pid')
                alive = False
                if pid:
                    try:
                        proc = psutil.Process(pid)
                        if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                            alive = True
                            with process_lock:
                                running_processes[game_id] = {
                                    'pid': pid, 'startedAt': time.time(),
                                    'autoRestart': game.get('autoRestart', False)
                                }
                            stats = update_process_stats(game_id)
                            game['cpu'] = stats['cpu']
                            game['memory'] = stats['memory']
                            game['uptime'] = stats['uptime']
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                if not alive:
                    game['status'] = 'stopped'; game['pid'] = None
                    game['cpu'] = 0; game['memory'] = 0; game['uptime'] = 0
    save_games(games)
    return jsonify(games)

@app.route('/api/games', methods=['POST'])
def api_add_game():
    games = load_games()
    data = request.get_json()
    max_id = max((g['id'] for g in games), default=0)
    new_game = {
        'id': max_id + 1,
        'name': data.get('name', 'New Game'),
        'exePath': data.get('exePath', ''),
        'args': data.get('args', ''),
        'status': 'stopped', 'pid': None,
        'icon': data.get('icon', '🎮'),
        'category': data.get('category', 'Uncategorized'),
        'lastStarted': None, 'cpu': 0, 'memory': 0, 'uptime': 0,
        'autoRestart': data.get('autoRestart', False),
        'workDir': data.get('workDir', '/opt'),
        'steamAppId': data.get('steamAppId', None),
        'downloading': False
    }
    games.append(new_game)
    save_games(games)
    logger.info(f"Added new game: {new_game['name']} (ID={new_game['id']})")
    return jsonify(new_game), 201

@app.route('/api/games/<int:game_id>', methods=['PUT'])
def api_update_game(game_id):
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    data = request.get_json()
    for key in ['name', 'exePath', 'args', 'icon', 'category', 'autoRestart', 'workDir', 'steamAppId']:
        if key in data:
            game[key] = data[key]
    save_games(games)
    logger.info(f"Updated game: {game['name']} (ID={game_id})")
    return jsonify(game)

@app.route('/api/games/<int:game_id>', methods=['DELETE'])
def api_delete_game(game_id):
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    with process_lock:
        if game_id in running_processes:
            info = running_processes.pop(game_id)
            try: kill_process_tree(info['pid'])
            except: pass
    games = [g for g in games if g['id'] != game_id]
    save_games(games)
    logger.info(f"Deleted game: {game['name']} (ID={game_id})")
    return jsonify({'success': True})

@app.route('/api/games/<int:game_id>/start', methods=['POST'])
def api_start_game(game_id):
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    if game['status'] == 'running':
        return jsonify({'error': 'Game already running'}), 400
    if start_game_process(game):
        with process_lock:
            info = running_processes.get(game_id, {})
            game['pid'] = info.get('pid', game.get('pid'))
        game['status'] = 'running'
        game['lastStarted'] = datetime.now().isoformat()
        game['cpu'] = 0; game['memory'] = 0; game['uptime'] = 0
        save_games(games)
        logger.info(f"Game started: {game['name']} (ID={game_id})")
        return jsonify(game)
    else:
        return jsonify({'error': 'Failed to start game process. Check executable path and permissions.'}), 500

@app.route('/api/games/<int:game_id>/stop', methods=['POST'])
def api_stop_game(game_id):
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    # 允许 stop 在任何非 stopped 状态下执行（包括 running、restarting）
    if game['status'] == 'stopped':
        return jsonify({'error': 'Game not running'}), 400
    
    # 1. 先杀 running_processes 中记录的进程
    with process_lock:
        info = running_processes.get(game_id)
        if info:
            info['autoRestart'] = False
            try: kill_process_tree(info['pid'])
            except: pass
            running_processes.pop(game_id, None)
    
    # 2. 再通过 game['pid'] 和可执行文件路径全局搜索，确保 fork 的子进程也被杀掉
    pid = game.get('pid')
    exe_path = game.get('exePath', '')
    if pid:
        try:
            kill_process_tree(pid)
        except Exception:
            pass
    
    # 3. 如果可执行文件路径存在，全局搜索同名进程并杀掉（处理 fork 后父进程退出的情况）
    if exe_path:
        exe_name = os.path.basename(exe_path) if exe_path else ''
        try:
            killed_any = False
            for proc in psutil.process_iter(['pid', 'exe', 'name', 'cmdline']):
                try:
                    # 跳过自身（gunicorn/python）
                    if proc.pid == os.getpid():
                        continue
                    proc_exe = proc.info.get('exe', '') or ''
                    proc_name = proc.info.get('name', '') or ''
                    proc_cmdline = ' '.join(proc.info.get('cmdline', []) or [])
                    if not proc_cmdline and not proc_exe:
                        continue
                    
                    # 多种匹配策略
                    matched = False
                    # 策略A: 精确匹配可执行文件路径
                    if proc_exe and proc_exe == exe_path:
                        matched = True
                    # 策略B: 进程名匹配可执行文件名
                    elif proc_name and exe_name and proc_name == exe_name:
                        matched = True
                    # 策略C: 命令行包含可执行文件路径或文件名
                    elif exe_path and exe_path in proc_cmdline:
                        matched = True
                    elif exe_name and exe_name in proc_cmdline:
                        matched = True
                    # 策略D: workDir 路径出现在 cmdline 中（DayZ 子进程可能只显示相对路径）
                    elif game.get('workDir') and game['workDir'] in proc_cmdline:
                        matched = True
                    
                    if matched:
                        logger.info(f"Stop: killing orphaned process PID={proc.pid} name={proc_name} cmdline={proc_cmdline[:120]}")
                        try:
                            kill_process_tree(proc.pid)
                            killed_any = True
                        except Exception:
                            pass
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            if not killed_any:
                logger.info(f"Stop: no orphaned processes found for exe_path={exe_path}")
        except Exception as e:
            logger.error(f"Stop: error scanning processes: {e}")
    
    game['status'] = 'stopped'; game['pid'] = None
    game['cpu'] = 0; game['memory'] = 0; game['uptime'] = 0
    save_games(games)
    logger.info(f"Game stopped: {game['name']} (ID={game_id})")
    return jsonify(game)

@app.route('/api/games/<int:game_id>/restart', methods=['POST'])
def api_restart_game(game_id):
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    logger.info(f"Restarting game: {game['name']} (ID={game_id})")
    
    # 1. 先杀 running_processes 中记录的进程
    with process_lock:
        info = running_processes.get(game_id)
        if info:
            info['autoRestart'] = False
            try: kill_process_tree(info['pid'])
            except: pass
            running_processes.pop(game_id, None)
    
    # 2. 再通过 game['pid'] 和可执行文件路径全局搜索，确保 fork 的子进程也被杀掉
    pid = game.get('pid')
    exe_path = game.get('exePath', '')
    if pid:
        try:
            kill_process_tree(pid)
        except Exception:
            pass
    
    # 3. 全局搜索同名进程并杀掉（增强匹配策略）
    if exe_path:
        exe_name = os.path.basename(exe_path) if exe_path else ''
        try:
            killed_any = False
            for proc in psutil.process_iter(['pid', 'exe', 'name', 'cmdline']):
                try:
                    # 跳过自身
                    if proc.pid == os.getpid():
                        continue
                    proc_exe = proc.info.get('exe', '') or ''
                    proc_name = proc.info.get('name', '') or ''
                    proc_cmdline = ' '.join(proc.info.get('cmdline', []) or [])
                    if not proc_cmdline and not proc_exe:
                        continue
                    
                    matched = False
                    if proc_exe and proc_exe == exe_path:
                        matched = True
                    elif proc_name and exe_name and proc_name == exe_name:
                        matched = True
                    elif exe_path and exe_path in proc_cmdline:
                        matched = True
                    elif exe_name and exe_name in proc_cmdline:
                        matched = True
                    elif game.get('workDir') and game['workDir'] in proc_cmdline:
                        matched = True
                    
                    if matched:
                        logger.info(f"Restart: killing orphaned process PID={proc.pid} name={proc_name} cmdline={proc_cmdline[:120]}")
                        try:
                            kill_process_tree(proc.pid)
                            killed_any = True
                        except Exception:
                            pass
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            if not killed_any:
                logger.info(f"Restart: no orphaned processes found for exe_path={exe_path}")
        except Exception as e:
            logger.error(f"Restart: error scanning processes: {e}")
    
    game['status'] = 'restarting'; game['pid'] = None
    game['cpu'] = 0; game['memory'] = 0
    save_games(games)
    def delayed_restart():
        time.sleep(2)  # 等2秒确保进程完全清理
        games_reload = load_games()
        g = next((g for g in games_reload if g['id'] == game_id), None)
        if g:
            start_game_process(g)
            g['status'] = 'running'
            g['lastStarted'] = datetime.now().isoformat()
            g['cpu'] = 0; g['memory'] = 0; g['uptime'] = 0
            save_games(games_reload)
            logger.info(f"Game restarted: {g['name']} (ID={game_id})")
    threading.Thread(target=delayed_restart, daemon=True).start()
    return jsonify(game)

@app.route('/api/games/batch', methods=['POST'])
def api_batch_action():
    data = request.get_json()
    action = data.get('action')
    ids = data.get('ids', [])
    if not action or not isinstance(ids, list):
        return jsonify({'error': 'Invalid request'}), 400
    logger.info(f"Batch {action} on games: {ids}")
    results = []
    for game_id in ids:
        try:
            games = load_games()
            game = next((g for g in games if g['id'] == game_id), None)
            if not game: continue
            if action == 'start' and game['status'] != 'running':
                if start_game_process(game):
                    game['status'] = 'running'
                    game['lastStarted'] = datetime.now().isoformat()
                    game['cpu'] = 0; game['memory'] = 0; game['uptime'] = 0
                    save_games(games)
                    results.append({'id': game_id, 'status': 'started'})
            elif action == 'stop':
                with process_lock:
                    info = running_processes.get(game_id)
                    if info:
                        info['autoRestart'] = False
                        try: kill_process_tree(info['pid'])
                        except: pass
                        running_processes.pop(game_id, None)
                game['status'] = 'stopped'; game['pid'] = None
                game['cpu'] = 0; game['memory'] = 0; game['uptime'] = 0
                save_games(games)
                results.append({'id': game_id, 'status': 'stopped'})
        except Exception as e:
            logger.error(f"Batch action failed for game {game_id}: {e}")
            results.append({'id': game_id, 'status': 'error', 'error': str(e)})
    return jsonify({'results': results})

# ==================== 下载 API ====================

@app.route('/api/games/<int:game_id>/download', methods=['POST'])
def api_download_game(game_id):
    """下载游戏服务器文件"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    steam_app_id = game.get('steamAppId')
    if not steam_app_id:
        return jsonify({'error': '此游戏没有关联的 Steam AppID，无法自动下载。请手动安装游戏文件。'}), 400

    # 启动下载（内部会先装依赖）
    work_dir = game.get('workDir', '/opt')
    if download_game_server(game_id, game['name'], work_dir, steam_app_id):
        return jsonify({'status': 'running', 'message': f'开始下载 {game["name"]}...', 'taskId': f'game-{game_id}'})
    else:
        return jsonify({'error': '下载启动失败'}), 500

@app.route('/api/games/<int:game_id>/download/status', methods=['GET'])
def api_download_status(game_id):
    """获取下载状态"""
    task_id = f'game-{game_id}'
    with download_lock:
        task = download_tasks.get(task_id)
    if not task:
        return jsonify({'status': 'none'})
    return jsonify(task)

@app.route('/api/games/<int:game_id>/download/log', methods=['GET'])
def api_download_log(game_id):
    """获取下载/安装日志（增量轮询）"""
    task_id = f'game-{game_id}'
    offset = request.args.get('offset', 0, type=int)
    result = read_log_tail(task_id, offset)
    with download_lock:
        task = download_tasks.get(task_id, {})
    return jsonify({
        'offset': result['offset'],
        'lines': result['lines'],
        'status': task.get('status', 'none'),
        'exitCode': task.get('exitCode'),
        'finished': task.get('status') in ('completed', 'failed'),
        'waitingInput': task.get('waitingInput', False)
    })

@app.route('/api/install-deps/log', methods=['GET'])
def api_deps_log():
    """获取依赖安装日志（增量轮询）"""
    task_id = 'deps-install'
    offset = request.args.get('offset', 0, type=int)
    result = read_log_tail(task_id, offset)
    with download_lock:
        task = download_tasks.get(task_id, {})
    return jsonify({
        'offset': result['offset'],
        'lines': result['lines'],
        'status': task.get('status', 'none'),
        'exitCode': task.get('exitCode'),
        'finished': task.get('status') in ('completed', 'failed'),
        'waitingInput': task.get('waitingInput', False)
    })

# ==================== 交互式 stdin 输入 API ====================

@app.route('/api/tasks/<task_id>/stdin', methods=['POST'])
def api_task_stdin(task_id):
    """向正在运行的任务发送 stdin 输入（如 Steam Guard 验证码）"""
    data = request.get_json() or {}
    text = data.get('text', '').strip()
    if not text:
        return jsonify({'error': 'text is required'}), 400
    ok, err = send_stdin(task_id, text)
    if not ok:
        return jsonify({'error': err}), 400

    # 清除等待输入状态
    with download_lock:
        if task_id in download_tasks:
            download_tasks[task_id]['waitingInput'] = False

    return jsonify({'status': 'ok', 'message': '输入已发送'})

# ==================== 配置文件管理 API ====================

@app.route('/api/games/<int:game_id>/configs', methods=['GET'])
def api_list_configs(game_id):
    """列出游戏的配置文件"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    work_dir = game.get('workDir', '/opt')
    configs = []

    # 从预设中获取已知配置文件
    for preset in GAME_PRESETS:
        if preset.get('steamAppId') == game.get('steamAppId') or preset['name'] == game['name']:
            for cf in preset.get('configFiles', []):
                full_path = os.path.join(work_dir, cf)
                exists = os.path.isfile(full_path)
                size = os.path.getsize(full_path) if exists else 0
                configs.append({
                    'name': cf,
                    'path': full_path,
                    'exists': exists,
                    'size': size
                })
            break

    # 额外扫描常见配置文件名
    if not configs:
        for root, dirs, files in os.walk(work_dir):
            for f in files:
                if f.endswith(('.cfg', '.ini', '.json', '.xml', '.toml', '.yaml', '.yml', '.properties', '.txt')):
                    full_path = os.path.join(root, f)
                    rel = os.path.relpath(full_path, work_dir)
                    configs.append({
                        'name': rel,
                        'path': full_path,
                        'exists': True,
                        'size': os.path.getsize(full_path)
                    })
            break  # 只扫一层

    return jsonify({'workDir': work_dir, 'configs': configs})


def _build_game_config_list(game):
    work_dir = game.get('workDir', '/opt')
    configs = []

    for preset in GAME_PRESETS:
        if preset.get('steamAppId') == game.get('steamAppId') or preset['name'] == game['name']:
            for cf in preset.get('configFiles', []):
                full_path = os.path.join(work_dir, cf)
                exists = os.path.isfile(full_path)
                size = os.path.getsize(full_path) if exists else 0
                configs.append({
                    'name': cf,
                    'path': full_path,
                    'exists': exists,
                    'size': size
                })
            break

    if not configs:
        for root, dirs, files in os.walk(work_dir):
            for f in files:
                if f.endswith(('.cfg', '.ini', '.json', '.xml', '.toml', '.yaml', '.yml', '.properties', '.txt')):
                    full_path = os.path.join(root, f)
                    rel = os.path.relpath(full_path, work_dir)
                    configs.append({
                        'name': rel,
                        'path': full_path,
                        'exists': True,
                        'size': os.path.getsize(full_path)
                    })
            break

    return configs

@app.route('/api/games/<int:game_id>/configs/ui', methods=['GET'])
def api_configs_ui(game_id):
    """获取游戏配置文件的 UI 结构化数据"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    work_dir = game.get('workDir', '/opt')
    configs = []
    for cfg in _build_game_config_list(game):
        entry = {
            'path': cfg['path'],
            'title': cfg.get('name') or os.path.basename(cfg['path']),
            'desc': cfg['path'],
            'exists': cfg['exists'],
            'size': cfg['size']
        }
        if cfg['exists']:
            try:
                content = Path(cfg['path']).read_text('utf-8', errors='replace')
            except Exception:
                content = ''
            entry['data'] = {
                'sections': [
                    {
                        'title': 'Raw File',
                        'fields': [
                            {
                                'key': 'content',
                                'label': 'Content',
                                'type': 'textarea',
                                'value': content
                            }
                        ]
                    }
                ]
            }
        configs.append(entry)

    return jsonify({'missionDir': work_dir, 'configs': configs})

@app.route('/api/games/<int:game_id>/configs/save-ui', methods=['POST'])
def api_configs_save_ui(game_id):
    """保存 UI 编辑器中的配置数据到文件"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json() or {}
    config_path = data.get('path', '').strip()
    ui_data = data.get('data', {})
    if not config_path:
        return jsonify({'error': 'No config path'}), 400

    content = None
    if isinstance(ui_data, dict):
        sections = ui_data.get('sections')
        if isinstance(sections, list):
            for section in sections:
                if not isinstance(section, dict):
                    continue
                for field in section.get('fields', []):
                    if field.get('key') == 'content':
                        content = field.get('value')
                        break
                if content is not None:
                    break
        if content is None and isinstance(ui_data.get('content'), str):
            content = ui_data.get('content')

    if content is None:
        return jsonify({'error': 'No config content provided'}), 400

    work_dir = os.path.realpath(game.get('workDir', '/opt'))
    real_path = os.path.realpath(config_path)
    if not real_path.startswith(work_dir):
        return jsonify({'error': 'Access denied'}), 403

    try:
        if os.path.exists(real_path):
            bak_path = real_path + '.bak'
            shutil.copy2(real_path, bak_path)
        os.makedirs(os.path.dirname(real_path), exist_ok=True)
        Path(real_path).write_text(content, 'utf-8')
        return jsonify({'success': True, 'path': real_path, 'message': '配置已保存'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/configs/read', methods=['POST'])
def api_read_config(game_id):
    """读取配置文件内容"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json()
    file_path = data.get('path', '')
    if not file_path:
        return jsonify({'error': 'No file path'}), 400

    # 安全检查：必须在工作目录内
    work_dir = os.path.realpath(game.get('workDir', '/opt'))
    real_path = os.path.realpath(file_path)
    if not real_path.startswith(work_dir):
        return jsonify({'error': 'Access denied: file outside work directory'}), 403

    try:
        if os.path.isfile(real_path):
            content = Path(real_path).read_text('utf-8', errors='replace')
            return jsonify({'path': real_path, 'content': content, 'exists': True})
        else:
            return jsonify({'path': real_path, 'content': '', 'exists': False})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/configs/save', methods=['POST'])
def api_save_config(game_id):
    """保存配置文件内容"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json()
    file_path = data.get('path', '')
    content = data.get('content', '')

    if not file_path:
        return jsonify({'error': 'No file path'}), 400

    # 安全检查
    work_dir = os.path.realpath(game.get('workDir', '/opt'))
    real_path = os.path.realpath(file_path)
    if not real_path.startswith(work_dir):
        return jsonify({'error': 'Access denied: file outside work directory'}), 403

    try:
        # 自动创建目录
        os.makedirs(os.path.dirname(real_path), exist_ok=True)
        Path(real_path).write_text(content, 'utf-8')
        logger.info(f"Config saved: {real_path} for game [{game_id}]")
        return jsonify({'success': True, 'path': real_path})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/configs/create', methods=['POST'])
def api_create_config(game_id):
    """创建新的配置文件"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json()
    file_name = data.get('name', '')
    content = data.get('content', '')

    if not file_name:
        return jsonify({'error': 'No file name'}), 400

    work_dir = os.path.realpath(game.get('workDir', '/opt'))
    real_path = os.path.realpath(os.path.join(work_dir, file_name))

    if not real_path.startswith(work_dir):
        return jsonify({'error': 'Access denied'}), 403

    try:
        os.makedirs(os.path.dirname(real_path), exist_ok=True)
        Path(real_path).write_text(content, 'utf-8')
        logger.info(f"Config created: {real_path} for game [{game_id}]")
        return jsonify({'success': True, 'path': real_path})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ==================== 文件管理 API ====================

def _safe_work_path(work_dir, relative_path):
    """安全检查：确保路径不越出工作目录"""
    work_real = os.path.realpath(work_dir)
    if not os.path.isdir(work_real):
        os.makedirs(work_real, exist_ok=True)
    # 将相对路径拼接并 realpath
    target = os.path.realpath(os.path.join(work_real, relative_path.lstrip('/')))
    if not target.startswith(work_real + os.sep) and target != work_real:
        return None
    return target

def _scan_directory(work_dir, relative_dir='', depth=1):
    """扫描目录，返回文件树"""
    base = _safe_work_path(work_dir, relative_dir)
    if not base or not os.path.isdir(base):
        return []
    entries = []
    try:
        items = sorted(os.listdir(base), key=lambda x: (not os.path.isdir(os.path.join(base, x)), x.lower()))
        for name in items:
            full = os.path.join(base, name)
            is_dir = os.path.isdir(full)
            entry = {
                'name': name,
                'path': (relative_dir + '/' + name).lstrip('/') if relative_dir else name,
                'isDir': is_dir,
                'size': os.path.getsize(full) if not is_dir else 0,
            }
            if is_dir and depth > 0:
                children = _scan_directory(work_dir, entry['path'], depth - 1)
                if children:
                    entry['children'] = children
                    entry['hasChildren'] = True
                else:
                    entry['hasChildren'] = False
            entries.append(entry)
    except PermissionError:
        pass
    return entries

@app.route('/api/games/<int:game_id>/files', methods=['GET'])
def api_list_files(game_id):
    """浏览目录树"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    work_dir = game.get('workDir', '/opt')
    relative_dir = request.args.get('dir', '')
    # depth=0 表示只取当前层（默认），depth>0 递归子目录
    depth = request.args.get('depth', 0, type=int)

    tree = _scan_directory(work_dir, relative_dir, depth=depth)
    return jsonify({'workDir': work_dir, 'currentDir': relative_dir or '', 'tree': tree})

@app.route('/api/games/<int:game_id>/files/read', methods=['POST'])
def api_read_file(game_id):
    """读取文件内容"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json()
    path = data.get('path', '')
    if not path:
        return jsonify({'error': 'No path provided'}), 400

    work_dir = game.get('workDir', '/opt')
    target = _safe_work_path(work_dir, path)
    if not target:
        return jsonify({'error': 'Access denied'}), 403

    try:
        if not os.path.isfile(target):
            return jsonify({'error': 'File not found', 'exists': False}), 404

        # 限制大小：超过 5MB 不通过 web 编辑器读取
        size = os.path.getsize(target)
        if size > 5 * 1024 * 1024:
            return jsonify({'error': 'File too large (>5MB), please edit via SSH', 'size': size}), 413

        content = Path(target).read_text('utf-8', errors='replace')
        return jsonify({
            'path': target,
            'relPath': path,
            'content': content,
            'size': size,
            'exists': True
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/files/save', methods=['POST'])
def api_save_file(game_id):
    """保存文件内容（自动备份）"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json()
    path = data.get('path', '')
    content = data.get('content', '')
    if not path:
        return jsonify({'error': 'No path provided'}), 400

    work_dir = game.get('workDir', '/opt')
    target = _safe_work_path(work_dir, path)
    if not target:
        return jsonify({'error': 'Access denied'}), 403

    try:
        # 自动备份
        if os.path.isfile(target):
            bak_path = target + '.bak'
            shutil.copy2(target, bak_path)

        os.makedirs(os.path.dirname(target), exist_ok=True)
        Path(target).write_text(content, 'utf-8')
        size = os.path.getsize(target)
        logger.info(f"File saved: {target} ({size} bytes) for game [{game_id}]")
        return jsonify({'success': True, 'path': target, 'size': size})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/files/create', methods=['POST'])
def api_create_file(game_id):
    """创建文件或文件夹"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json()
    path = data.get('path', '')
    is_dir = data.get('isDir', False)
    content = data.get('content', '')
    if not path:
        return jsonify({'error': 'No path provided'}), 400

    work_dir = game.get('workDir', '/opt')
    target = _safe_work_path(work_dir, path)
    if not target:
        return jsonify({'error': 'Access denied'}), 403

    try:
        if os.path.exists(target):
            return jsonify({'error': 'File or directory already exists'}), 409

        os.makedirs(os.path.dirname(target), exist_ok=True)
        if is_dir:
            os.makedirs(target, exist_ok=True)
            logger.info(f"Directory created: {target} for game [{game_id}]")
        else:
            Path(target).write_text(content, 'utf-8')
            logger.info(f"File created: {target} for game [{game_id}]")

        return jsonify({'success': True, 'path': target, 'isDir': is_dir})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/files/delete', methods=['POST'])
def api_delete_file(game_id):
    """删除文件或文件夹"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json()
    path = data.get('path', '')
    if not path:
        return jsonify({'error': 'No path provided'}), 400

    work_dir = game.get('workDir', '/opt')
    target = _safe_work_path(work_dir, path)
    if not target:
        return jsonify({'error': 'Access denied'}), 403

    try:
        if not os.path.exists(target):
            return jsonify({'error': 'Not found'}), 404

        if os.path.isdir(target):
            shutil.rmtree(target)
        else:
            os.remove(target)

        logger.info(f"Deleted: {target} for game [{game_id}]")
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/files/rename', methods=['POST'])
def api_rename_file(game_id):
    """重命名文件或文件夹"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json()
    old_path = data.get('oldPath', '')
    new_path = data.get('newPath', '')
    if not old_path or not new_path:
        return jsonify({'error': 'oldPath and newPath are required'}), 400

    work_dir = game.get('workDir', '/opt')
    old_target = _safe_work_path(work_dir, old_path)
    new_target = _safe_work_path(work_dir, new_path)
    if not old_target or not new_target:
        return jsonify({'error': 'Access denied'}), 403

    try:
        if not os.path.exists(old_target):
            return jsonify({'error': 'Source not found'}), 404
        if os.path.exists(new_target):
            return jsonify({'error': 'Target already exists'}), 409

        os.makedirs(os.path.dirname(new_target), exist_ok=True)
        os.rename(old_target, new_target)
        logger.info(f"Renamed: {old_target} -> {new_target} for game [{game_id}]")
        return jsonify({'success': True, 'oldPath': old_path, 'newPath': new_path})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/files/undo', methods=['POST'])
def api_undo_file(game_id):
    """撤销修改：从 .bak 备份恢复文件"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    data = request.get_json()
    path = data.get('path', '')
    if not path:
        return jsonify({'error': 'No path provided'}), 400

    work_dir = game.get('workDir', '/opt')
    target = _safe_work_path(work_dir, path)
    if not target:
        return jsonify({'error': 'Access denied'}), 403

    bak_path = target + '.bak'
    try:
        if not os.path.isfile(bak_path):
            return jsonify({'error': 'No backup found (.bak file does not exist)', 'recoverable': False}), 404

        # 恢复备份
        shutil.copy2(bak_path, target)
        size = os.path.getsize(target)
        logger.info(f"Undo (restored from backup): {target} for game [{game_id}]")
        return jsonify({'success': True, 'path': target, 'size': size, 'message': '已从 .bak 备份恢复'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/files/download', methods=['GET'])
def api_download_file(game_id):
    """下载文件到本地"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    path = request.args.get('path', '')
    if not path:
        return jsonify({'error': 'No path provided'}), 400

    work_dir = game.get('workDir', '/opt')
    target = _safe_work_path(work_dir, path)
    if not target:
        return jsonify({'error': 'Access denied'}), 403

    try:
        if not os.path.isfile(target):
            return jsonify({'error': 'File not found'}), 404

        # 安全获取文件名
        filename = os.path.basename(target)
        logger.info(f"Download file: {target} for game [{game_id}]")
        return send_from_directory(
            os.path.dirname(target),
            filename,
            as_attachment=True,
            download_name=filename
        )
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/games/<int:game_id>/files/upload', methods=['POST'])
def api_upload_file(game_id):
    """上传文件到游戏工作目录"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404

    if 'file' not in request.files:
        return jsonify({'error': 'No file part in request'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No file selected'}), 400

    # 目标目录（相对于工作目录）
    relative_dir = request.form.get('dir', '')
    work_dir = game.get('workDir', '/opt')

    # 安全检查
    target_dir = _safe_work_path(work_dir, relative_dir)
    if not target_dir:
        return jsonify({'error': 'Access denied'}), 403

    try:
        # 安全文件名（去除路径穿越风险）
        safe_name = os.path.basename(file.filename)
        if not safe_name:
            return jsonify({'error': 'Invalid filename'}), 400

        os.makedirs(target_dir, exist_ok=True)
        target_path = os.path.join(target_dir, safe_name)

        # 如果文件已存在，先备份
        if os.path.isfile(target_path):
            bak_path = target_path + '.bak'
            shutil.copy2(target_path, bak_path)

        file.save(target_path)
        size = os.path.getsize(target_path)
        rel_path = (relative_dir + '/' + safe_name).lstrip('/') if relative_dir else safe_name
        logger.info(f"Uploaded file: {target_path} ({size} bytes) for game [{game_id}]")
        return jsonify({
            'success': True,
            'path': rel_path,
            'size': size,
            'message': f'文件 {safe_name} 已上传'
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ==================== Mod 管理 API ====================

@app.route('/api/games/<int:game_id>/mods', methods=['GET'])
def api_list_mods(game_id):
    """列出游戏的 Mod（已挂载和已下载未挂载）"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    work_dir = game.get('workDir', '/opt')
    mods_dir = os.path.join(work_dir, 'mods')
    mounted_mods = []
    downloaded_mods = []
    if os.path.isdir(mods_dir):
        try:
            for mod_id in sorted(os.listdir(mods_dir)):
                mod_path = os.path.join(mods_dir, mod_id)
                if os.path.isdir(mod_path):
                    total_size = 0
                    for dirpath, dirnames, filenames in os.walk(mod_path):
                        for f in filenames:
                            try:
                                total_size += os.path.getsize(os.path.join(dirpath, f))
                            except:
                                pass
                    downloaded_mods.append({
                        'publishedId': mod_id, 'name': mod_id,
                        'size': total_size, 'exists': True
                    })
        except Exception as e:
            logger.error(f"Error listing mods: {e}")
    mods_order_path = os.path.join(work_dir, 'mods_order.json')
    mounted_ids = []
    if os.path.exists(mods_order_path):
        try:
            mounted_ids = json.loads(Path(mods_order_path).read_text('utf-8'))
        except:
            pass
    mounted_set = set(mounted_ids)
    for mid in mounted_ids:
        mod_path = os.path.join(mods_dir, mid)
        if os.path.isdir(mod_path):
            total_size = 0
            for dirpath, dirnames, filenames in os.walk(mod_path):
                for f in filenames:
                    try:
                        total_size += os.path.getsize(os.path.join(dirpath, f))
                    except:
                        pass
            mounted_mods.append({
                'publishedId': mid, 'name': mid,
                'size': total_size, 'exists': True
            })
    downloaded_mods = [m for m in downloaded_mods if m['publishedId'] not in mounted_set]
    return jsonify({'mountedMods': mounted_mods, 'downloadedMods': downloaded_mods})


@app.route('/api/games/<int:game_id>/mods/download', methods=['POST'])
def api_download_mod(game_id):
    """下载 Mod（通过 SteamCMD workshop_download_item）"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    data = request.get_json() or {}
    mod_id = data.get('modId', '').strip()
    if not mod_id:
        return jsonify({'error': 'Mod ID is required'}), 400
    steam_app_id = game.get('steamAppId')
    if not steam_app_id:
        return jsonify({'error': '\u6b64\u6e38\u620f\u6ca1\u6709\u5173\u8054\u7684 Steam AppID\uff0c\u65e0\u6cd5\u901a\u8fc7 SteamCMD \u4e0b\u8f7d Mod'}), 400
    work_dir = game.get('workDir', '/opt')
    mods_dir = os.path.join(work_dir, 'mods')
    os.makedirs(mods_dir, exist_ok=True)
    task_id = f'mod-{game_id}-{mod_id}'
    def do_download():
        append_log(task_id, "=" * 60)
        append_log(task_id, "[{0}] \u5f00\u59cb\u4e0b\u8f7d Mod: {1}".format(datetime.now().strftime('%H:%M:%S'), mod_id))
        append_log(task_id, "  \u6e38\u620f AppID: {0}".format(steam_app_id))
        append_log(task_id, "  Mod ID: {0}".format(mod_id))
        append_log(task_id, "=" * 60)
        settings = load_settings()
        steam_user = settings.get('steamUser', '').strip()
        steam_pass = settings.get('steamPass', '').strip()
        login_cmd = '+login anonymous'
        if steam_user and steam_pass:
            login_cmd = '+login {0} {1}'.format(steam_user, steam_pass)
        steamcmd_cmd = "steamcmd {0} +workshop_download_item {1} {2} +quit".format(login_cmd, steam_app_id, mod_id)
        append_log(task_id, "\n\u6267\u884c\u547d\u4ee4: {0}".format(steamcmd_cmd))
        rc, _ = run_cmd_live(task_id, steamcmd_cmd, timeout=7200, interactive=bool(steam_user))
        if rc == 0:
            steam_cache = os.path.expanduser('~/.steam/steam/steamapps/workshop/content/{0}/{1}'.format(steam_app_id, mod_id))
            if os.path.isdir(steam_cache):
                dest_dir = os.path.join(mods_dir, mod_id)
                if os.path.exists(dest_dir):
                    shutil.rmtree(dest_dir)
                shutil.copytree(steam_cache, dest_dir)
                append_log(task_id, "\n\u2705 Mod \u5df2\u4e0b\u8f7d\u5e76\u5b89\u88c5\u5230: {0}".format(dest_dir))
                mods_order_path = os.path.join(work_dir, 'mods_order.json')
                mounted_ids = []
                if os.path.exists(mods_order_path):
                    try:
                        mounted_ids = json.loads(Path(mods_order_path).read_text('utf-8'))
                    except:
                        pass
                if mod_id not in mounted_ids:
                    mounted_ids.append(mod_id)
                    Path(mods_order_path).write_text(json.dumps(mounted_ids, indent=2), 'utf-8')
                    append_log(task_id, "\u2705 Mod \u5df2\u81ea\u52a8\u6302\u8f7d")
            else:
                append_log(task_id, "\n\u26a0\ufe0f Mod \u5df2\u4e0b\u8f7d\u4f46\u672a\u627e\u5230\u7f13\u5b58\u76ee\u5f55: {0}".format(steam_cache))
                append_log(task_id, "\u8bf7\u5c1d\u8bd5\u624b\u52a8\u590d\u5236\u6587\u4ef6\u5230\u5de5\u4f5c\u76ee\u5f55")
            status = 'completed'
        else:
            append_log(task_id, "\n\u274c \u4e0b\u8f7d\u5931\u8d25\uff01\u9000\u51fa\u7801: {0}".format(rc))
            status = 'failed'
        with download_lock:
            download_tasks[task_id] = {'status': status, 'output': '', 'exitCode': rc, 'finishedAt': time.time()}
    with download_lock:
        download_tasks[task_id] = {'status': 'running', 'output': '', 'startedAt': time.time()}
    threading.Thread(target=do_download, daemon=True).start()
    return jsonify({'success': True, 'taskId': task_id, 'message': '\u5f00\u59cb\u4e0b\u8f7d Mod (ID: {0})...'.format(mod_id)})


@app.route('/api/games/<int:game_id>/mods/download/status', methods=['GET'])
def api_mod_download_status(game_id):
    """\u83b7\u53d6 Mod \u4e0b\u8f7d\u72b6\u6001"""
    task_id = request.args.get('taskId', '')
    if not task_id:
        return jsonify({'status': 'none'})
    with download_lock:
        task = download_tasks.get(task_id)
    if not task:
        return jsonify({'status': 'none'})
    return jsonify(task)


@app.route('/api/games/<int:game_id>/mods/mount', methods=['POST'])
def api_mount_mod(game_id):
    """\u6302\u8f7d/\u5378\u8f7d Mod"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    data = request.get_json() or {}
    published_id = data.get('publishedId', '')
    mount = data.get('mount', True)
    if not published_id:
        return jsonify({'error': 'publishedId is required'}), 400
    work_dir = game.get('workDir', '/opt')
    mods_order_path = os.path.join(work_dir, 'mods_order.json')
    mounted_ids = []
    if os.path.exists(mods_order_path):
        try:
            mounted_ids = json.loads(Path(mods_order_path).read_text('utf-8'))
        except:
            pass
    if mount:
        if published_id not in mounted_ids:
            mounted_ids.append(published_id)
            msg = 'Mod {0} \u5df2\u6302\u8f7d'.format(published_id)
    else:
        mounted_ids = [m for m in mounted_ids if m != published_id]
        msg = 'Mod {0} \u5df2\u5378\u8f7d'.format(published_id)
    Path(mods_order_path).write_text(json.dumps(mounted_ids, indent=2), 'utf-8')
    logger.info("Mod {0} {1} for game [{2}]".format(published_id, 'mounted' if mount else 'unmounted', game_id))
    return jsonify({'success': True, 'message': msg})


@app.route('/api/games/<int:game_id>/mods/reorder', methods=['POST'])
def api_reorder_mods(game_id):
    """\u91cd\u65b0\u6392\u5e8f Mod"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    data = request.get_json() or {}
    ordered_ids = data.get('orderedIds', [])
    if not isinstance(ordered_ids, list):
        return jsonify({'error': 'orderedIds must be an array'}), 400
    work_dir = game.get('workDir', '/opt')
    mods_order_path = os.path.join(work_dir, 'mods_order.json')
    Path(mods_order_path).write_text(json.dumps(ordered_ids, indent=2), 'utf-8')
    logger.info("Mod order updated for game [{0}]: {1}".format(game_id, ordered_ids))
    return jsonify({'success': True, 'message': 'Mod \u6392\u5e8f\u5df2\u66f4\u65b0'})


@app.route('/api/games/<int:game_id>/mods/delete', methods=['POST'])
def api_delete_mod(game_id):
    """\u5220\u9664 Mod"""
    games = load_games()
    game = next((g for g in games if g['id'] == game_id), None)
    if not game:
        return jsonify({'error': 'Game not found'}), 404
    data = request.get_json() or {}
    published_id = data.get('publishedId', '')
    if not published_id:
        return jsonify({'error': 'publishedId is required'}), 400
    work_dir = game.get('workDir', '/opt')
    mod_path = os.path.join(work_dir, 'mods', published_id)
    if os.path.exists(mod_path):
        try:
            if os.path.isdir(mod_path):
                shutil.rmtree(mod_path)
            else:
                os.remove(mod_path)
        except Exception as e:
            return jsonify({'error': 'Failed to delete mod files: {0}'.format(e)}), 500
    mods_order_path = os.path.join(work_dir, 'mods_order.json')
    if os.path.exists(mods_order_path):
        try:
            mounted_ids = json.loads(Path(mods_order_path).read_text('utf-8'))
            mounted_ids = [m for m in mounted_ids if m != published_id]
            Path(mods_order_path).write_text(json.dumps(mounted_ids, indent=2), 'utf-8')
        except:
            pass
    logger.info("Mod deleted: {0} for game [{1}]".format(published_id, game_id))
    return jsonify({'success': True, 'message': 'Mod {0} \u5df2\u5220\u9664'.format(published_id)})


# ==================== 系统 API ====================

@app.route('/api/system', methods=['GET'])
def api_system_info():
    games = load_games()
    running_count = sum(1 for g in games if g['status'] == 'running')
    total_cpu = 0.0; total_mem = 0.0
    for game in games:
        if game['status'] == 'running' and game['id'] in running_processes:
            stats = update_process_stats(game['id'])
            total_cpu += stats['cpu']; total_mem += stats['memory']
    mem = psutil.virtual_memory()
    swap = psutil.swap_memory()
    total_gb = round(mem.total / (1024 ** 3), 2)
    used_gb = round(mem.used / (1024 ** 3), 2)
    free_gb = round(mem.available / (1024 ** 3), 2)
    disk = psutil.disk_usage('/')
    disk_total_gb = round(disk.total / (1024 ** 3), 2)
    disk_used_gb = round(disk.used / (1024 ** 3), 2)
    disk_free_gb = round(disk.free / (1024 ** 3), 2)
    return jsonify({
        'hostname': os.uname().nodename if hasattr(os, 'uname') else 'localhost',
        'platform': sys.platform,
        'totalMemory': total_gb, 'usedMemory': used_gb, 'freeMemory': free_gb,
        'memoryPercent': mem.percent,
        'swapUsed': round(swap.used / (1024 ** 3), 2) if swap.total > 0 else 0,
        'swapTotal': round(swap.total / (1024 ** 3), 2),
        'cpuCount': psutil.cpu_count(),
        'cpuPercent': psutil.cpu_percent(interval=0.1),
        'diskTotal': disk_total_gb, 'diskUsed': disk_used_gb, 'diskFree': disk_free_gb,
        'diskPercent': disk.percent,
        'uptime': int(time.time() - psutil.boot_time()),
        'totalGames': len(games), 'runningGames': running_count,
        'totalCpuUsage': round(total_cpu, 2), 'totalMemUsage': round(total_mem, 2)
    })

@app.route('/api/presets', methods=['GET'])
def api_get_presets():
    return jsonify(GAME_PRESETS)

@app.route('/api/settings', methods=['GET'])
def api_get_settings():
    return jsonify(load_settings())

@app.route('/api/settings', methods=['POST'])
def api_save_settings():
    data = request.get_json()
    settings = load_settings()
    if 'lang' in data:
        settings['lang'] = data['lang']
    if 'steamUser' in data:
        settings['steamUser'] = data['steamUser']
    if 'steamPass' in data:
        settings['steamPass'] = data['steamPass']
    save_settings(settings)
    logger.info("Settings updated")
    return jsonify({'success': True, 'settings': settings})

@app.route('/api/check-steamcmd', methods=['GET'])
def api_check_steamcmd():
    """检查 steamcmd 是否已安装"""
    rc, out = run_cmd("which steamcmd 2>/dev/null || echo 'not found'", timeout=5)
    installed = 'not found' not in out
    return jsonify({'installed': installed, 'path': out.strip() if installed else None})

@app.route('/api/install-deps', methods=['POST'])
def api_install_deps():
    """手动安装依赖（异步，通过日志接口获取进度）"""
    install_dependencies()
    return jsonify({'success': True, 'taskId': 'deps-install', 'message': '开始安装依赖...'})

@app.route('/api/health', methods=['GET'])
def api_health():
    return jsonify({
        'status': 'ok', 'version': '2.0.0',
        'timestamp': datetime.now().isoformat(),
        'uptime': int(time.time() - psutil.boot_time())
    })

@app.route('/api/games/<int:game_id>/log', methods=['GET'])
def api_game_output_log(game_id):
    """获取游戏进程的输出日志（增量轮询，用于实时显示启动/运行日志）"""
    game_log_dir = DATA_DIR / 'game_logs'
    game_log_path = game_log_dir / f'game_{game_id}.log'
    offset = request.args.get('offset', 0, type=int)
    if not game_log_path.exists():
        return jsonify({'offset': 0, 'lines': [], 'message': 'No log file yet', 'finished': False, 'running': True})
    try:
        MAX_LINES_PER_REQUEST = 500  # 每次最多返回500行，防止数据量过大
        with open(game_log_path, 'r', encoding='utf-8', errors='replace') as f:
            f.seek(offset)
            lines = []
            new_offset = offset
            for _ in range(MAX_LINES_PER_REQUEST):
                line = f.readline()
                if not line:
                    break
                line = line.rstrip('\n')
                lines.append(line)
                new_offset = f.tell()
            # 如果还有更多行未读取，继续读完以获取准确的 offset（但不再添加到 lines）
            if len(lines) >= MAX_LINES_PER_REQUEST:
                f.read()
                new_offset = f.tell()
        
        # 检查进程是否真的还在运行
        running = False
        with process_lock:
            info = running_processes.get(game_id)
            if info:
                try:
                    proc = psutil.Process(info['pid'])
                    if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                        running = True
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
        
        if not running:
            games = load_games()
            g = next((g for g in games if g['id'] == game_id), None)
            if g and g.get('pid'):
                try:
                    proc = psutil.Process(g['pid'])
                    if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                        running = True
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
        
        # 确保 lines 不为 None
        if lines is None:
            lines = []
        
        return jsonify({
            'offset': new_offset,
            'lines': lines,
            'running': running,
            'finished': not running
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ==================== 启动 ====================
if __name__ == '__main__':
    get_default_games()
    logger.info("=" * 50)
    logger.info("  Game Manager Panel v2.0.0 Starting...")
    logger.info(f"  Platform: {sys.platform}")
    logger.info(f"  Data dir: {DATA_DIR}")
    logger.info(f"  Log dir:  {LOG_DIR}")
    logger.info("=" * 50)
    port = int(os.environ.get('PORT', 3000))
    debug = os.environ.get('DEBUG', 'false').lower() == 'true'
    app.run(host='0.0.0.0', port=port, debug=debug)


