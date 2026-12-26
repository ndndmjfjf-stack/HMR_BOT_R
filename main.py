# main.py — 7 self-ботов: индивидуальные тексты по каналам + DM автоответ
import discord
from discord.ext import commands
import asyncio
import datetime
import json
import os
import time
from pathlib import Path
from dotenv import load_dotenv
from typing import Dict, List, Optional, Set

BASE_DIR = Path(__file__).resolve().parent


def _candidate_paths(*paths: str) -> List[Path]:
    seen = set()
    result = []
    for item in paths:
        if not item:
            continue
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = (BASE_DIR / path).resolve()
        if path not in seen:
            seen.add(path)
            result.append(path)
    return result


def load_runtime_env() -> Optional[Path]:
    env_path = os.getenv("ENV_FILE")
    candidates = _candidate_paths(env_path, str(BASE_DIR / ".env"), str(BASE_DIR / "env"), ".env", "env")
    for candidate in candidates:
        if candidate.exists():
            load_dotenv(dotenv_path=str(candidate), override=False)
            print(f"✅ env файл загружен: {candidate}")
            return candidate
    return None


load_runtime_env()


def get_config_path() -> Path:
    custom = os.getenv("CONFIG_FILE")
    candidates = _candidate_paths(custom, str(BASE_DIR / "config.json"), "config.json")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return BASE_DIR / "config.json"


CONFIG_FILE = get_config_path()
MSK_OFFSET = 3

# ===== ИГНОР-ЛИСТ (жёстко в коде) =====
IGNORE_GLOBAL: Set[int] = {
    628606966540926978,
    935830522683334669,
    238339609245908992,
    1471869149126066317,
}
IGNORE_DM: Set[int] = set()

def is_dm_ignored(user_id: int) -> bool:
    return user_id in IGNORE_DM or user_id in IGNORE_GLOBAL

def is_globally_ignored(user_id: int) -> bool:
    return user_id in IGNORE_GLOBAL

# ===== DM АВТООТВЕТ =====
DM_AUTO_REPLY = (
    "👋 Привет! Я авто ответчик.\n\n"
    "Если хочешь создать тикет на вступления или у тебя есть вопрос — "
    "оставь его в нашем канале поддержки:\n\n"
    "👋 Hi! I'm an autoresponder.\n\n"
    "If you want to create a ticket for introductions or have a question, "
    "leave it in our support channel:\n\n"
    "https://discord.gg/p95ASn7Rc3\n\n"
    "✨ Переходи по ссылке, там помогут живые модераторы!"
)

DM_COOLDOWN_SECONDS = 86400

# ===== НАСТРОЙКИ SELF-БОТОВ (7 штук) =====
SELF_BOTS_CONFIG = [
    { "bot_index": 0, "token_env": "DISCORD_SELF_TOKEN_1" },
    { "bot_index": 1, "token_env": "DISCORD_SELF_TOKEN_2" },
    { "bot_index": 2, "token_env": "DISCORD_SELF_TOKEN_3" },
    { "bot_index": 3, "token_env": "DISCORD_SELF_TOKEN_4" },
    { "bot_index": 4, "token_env": "DISCORD_SELF_TOKEN_5" },
    { "bot_index": 5, "token_env": "DISCORD_SELF_TOKEN_6" },
    { "bot_index": 6, "token_env": "DISCORD_SELF_TOKEN_7" },
]

def discover_self_bots() -> List[dict]:
    result = []
    for cfg in SELF_BOTS_CONFIG:
        token = os.getenv(cfg["token_env"])
        if not token:
            print(f"   ⚠️ Self-бот #{cfg['bot_index']}: нет {cfg['token_env']} — пропуск")
            continue
        bot = dict(cfg)
        bot["token"] = token
        result.append(bot)
    return result


# ===== CONFIG =====
def resolve_image_path(image_path: Optional[str]) -> Optional[str]:
    if not image_path:
        return None

    candidates = []
    raw_path = Path(image_path).expanduser()
    if raw_path.is_absolute():
        candidates.append(raw_path)
    else:
        candidates.append((BASE_DIR / raw_path).resolve())
        candidates.append((Path.cwd() / raw_path).resolve())
        candidates.append((BASE_DIR / raw_path.name).resolve())

    for candidate in candidates:
        if candidate.exists():
            return str(candidate)

    if raw_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        return None

    for fallback in [BASE_DIR / "hmr_logo.jpg", BASE_DIR / "hmr_logo.png", BASE_DIR / "hmr_logo.jpeg"]:
        if fallback.exists():
            return str(fallback)

    return str(candidates[0]) if candidates else image_path


def load_global_config():
    config_path = get_config_path()
    if config_path.exists():
        with open(config_path, 'r', encoding='utf-8-sig') as f:
            return json.load(f)
    return {"channels": [], "send_report_on_start": False}


def save_global_config(config):
    config_path = get_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with open(config_path, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=4, ensure_ascii=False)


# ===== SELF-BOT INSTANCE =====
class SelfBotInstance:
    def __init__(self, cfg: dict, channels_config: List[Dict], total_self_bots: int):
        self.cfg = cfg
        self.bot_index = cfg["bot_index"]
        self.token = cfg["token"]
        self.total_bots = total_self_bots
        self.channels_config = channels_config
        self.client = None
        self.is_running = False
        self.channel_tasks = {}
        self._dm_reply_cache: Dict[int, float] = {}

    def get_current_time(self):
        return datetime.datetime.utcnow()

    def get_msk_time(self, dt=None):
        if dt is None:
            dt = self.get_current_time()
        return dt + datetime.timedelta(hours=MSK_OFFSET)

    def format_time(self, seconds):
        if seconds < 0:
            seconds = 0
        if seconds < 60:
            return f"{seconds:.0f} сек"
        if seconds < 3600:
            return f"{seconds / 60:.1f} мин"
        return f"{seconds / 3600:.1f} ч"

    def calculate_bot_interval(self, slowmode_seconds: int) -> float:
        return slowmode_seconds / self.total_bots if self.total_bots > 0 else slowmode_seconds

    def update_channel_config(self, channel_id: int, key: str, value):
        config = load_global_config()
        for channel in config["channels"]:
            if channel["channel_id"] == channel_id:
                channel[key] = value
                break
        save_global_config(config)
        for channel in self.channels_config:
            if channel["channel_id"] == channel_id:
                channel[key] = value
                break

    def should_bot_send_to_channel(self, channel_config: Dict) -> bool:
        bot_indices = channel_config.get("bot_indices", [])
        if not bot_indices:
            return True
        return self.bot_index in bot_indices

    def get_bot_message_for_channel(self, channel_config: Dict):
        """
        Возвращает (text, has_image, image_path) для текущего бота.
        Приоритет:
        1. bot_messages[str(bot_index)]  — индивидуальный текст
        2. channel_config["message"]      — общий fallback
        """
        bot_messages = channel_config.get("bot_messages", {})
        bi = str(self.bot_index)

        if bi in bot_messages:
            entry = bot_messages[bi]
            text = entry.get("text")
            has_image = entry.get("has_image", False)
            image_path = channel_config.get("image_path") if has_image else None
            if text:
                return text, has_image, image_path

        # fallback — общий message
        text = channel_config.get("message")
        if text:
            return text, False, None

        return None, False, None

    async def send_message(self, channel_config: Dict):
        channel_id = channel_config.get("channel_id")
        channel = self.client.get_channel(channel_id)
        if not channel:
            return False

        message_text, has_image, image_path = self.get_bot_message_for_channel(channel_config)

        if not message_text:
            return False

        resolved_image_path = resolve_image_path(image_path) if has_image else None
        try:
            if has_image and resolved_image_path and os.path.exists(resolved_image_path):
                channel_config["image_path"] = resolved_image_path
                with open(resolved_image_path, 'rb') as f:
                    await channel.send(
                        content=message_text,
                        file=discord.File(f, os.path.basename(resolved_image_path))
                    )
            else:
                await channel.send(message_text)

            now = self.get_current_time().isoformat()
            channel_config["last_message_time"] = now
            channel_config["last_bot_index"] = self.bot_index
            self.update_channel_config(channel_id, "last_message_time", now)
            self.update_channel_config(channel_id, "last_bot_index", self.bot_index)
            return True
        except discord.HTTPException as e:
            if e.status == 429:
                retry_after = getattr(e, 'retry_after', 60)
                await asyncio.sleep(retry_after)
                return await self.send_message(channel_config)
            print(f"   ❌ HTTP {e.status} в канале {channel_id}: {e}")
            return False
        except Exception as e:
            print(f"   ❌ Ошибка отправки в {channel_id}: {e}")
            return False

    async def channel_scheduler(self, channel_config: Dict):
        if not self.should_bot_send_to_channel(channel_config):
            return

        slowmode = channel_config.get("slowmode_seconds", 21600)
        while self.is_running:
            try:
                last_str = channel_config.get("last_message_time")
                last_bi = channel_config.get("last_bot_index", -1)
                now = self.get_current_time()

                if not last_str or last_bi == -1:
                    wait = self.calculate_bot_interval(slowmode) * self.bot_index
                    if wait > 0:
                        await asyncio.sleep(wait)
                    success = await self.send_message(channel_config)
                    await asyncio.sleep(slowmode if success else 60)
                    continue

                last_time = datetime.datetime.fromisoformat(last_str)
                interval = self.calculate_bot_interval(slowmode)
                offset = (self.bot_index - last_bi - 1 + self.total_bots) % self.total_bots + 1
                next_time = last_time + datetime.timedelta(seconds=interval * offset)

                while next_time <= now:
                    next_time += datetime.timedelta(seconds=slowmode)

                wait = (next_time - now).total_seconds()
                if wait > 0:
                    await asyncio.sleep(wait)

                success = await self.send_message(channel_config)
                if not success:
                    await asyncio.sleep(60)
            except Exception as e:
                print(f"   ❌ Планировщик канала {channel_config.get('channel_id')}: {e}")
                await asyncio.sleep(60)

    async def _has_bot_replied_recently(self, channel: discord.DMChannel, limit: int = 5) -> bool:
        try:
            async for msg in channel.history(limit=limit):
                if msg.author == self.client.user:
                    return True
            return False
        except Exception:
            return True

    async def _handle_dm_autoreply(self, message: discord.Message):
        user_id = message.author.id

        if is_dm_ignored(user_id):
            print(f"   🚫 DM-игнор: {user_id}")
            return

        if not message.content or not message.content.strip():
            return

        now = time.time()
        last = self._dm_reply_cache.get(user_id, 0)
        if now - last < DM_COOLDOWN_SECONDS:
            return

        try:
            if await self._has_bot_replied_recently(message.channel):
                self._dm_reply_cache[user_id] = now
                return
        except Exception:
            pass

        try:
            await message.author.send(DM_AUTO_REPLY)
            self._dm_reply_cache[user_id] = now
            print(f"   💬 DM-ответ → {message.author} ({user_id})")
        except discord.Forbidden:
            print(f"   ⚠️ DM закрыт: {user_id}")
            self._dm_reply_cache[user_id] = now
        except Exception as e:
            print(f"   ❌ DM-ответ: {e}")

    async def run(self):
        self.is_running = True

        try:
            intents = discord.Intents.default()
            intents.message_content = True
            intents.dm_messages = True
            self.client = commands.Bot(command_prefix="!", intents=intents, self_bot=True)
        except Exception:
            self.client = commands.Bot(command_prefix="!", self_bot=True)

        @self.client.event
        async def on_ready():
            print(f'✅ Self-бот #{self.bot_index} запущен (ID: {self.client.user.id})')

            status = [f"\n{'='*60}", f"🤖 SELF-БОТ #{self.bot_index}", f"{'='*60}"]
            my_ch = [ch for ch in self.channels_config
                     if ch.get("enabled", True) and self.should_bot_send_to_channel(ch)]
            status.append(f"📢 Каналов: {len(my_ch)}/{len(self.channels_config)}")
            for ch in my_ch:
                channel = self.client.get_channel(ch.get("channel_id"))
                name = channel.name if channel else f"ID:{ch.get('channel_id')}"
                has_custom = str(self.bot_index) in ch.get("bot_messages", {})
                mark = " ✨свой текст" if has_custom else " (общий)"
                status.append(f"   ✅ {name} (slow: {self.format_time(ch.get('slowmode_seconds', 21600))}){mark}")

            status.append(f"\n💬 DM автоответ: ВКЛ")
            status.append(f"🚫 Игнор DM: {len(IGNORE_DM)} | Глобал: {len(IGNORE_GLOBAL)}")
            status.append(f"🕒 МСК: {self.get_msk_time().strftime('%H:%M:%S')}")
            status.append(f"{'='*60}\n")
            for line in status:
                print(line)

            for ch_cfg in self.channels_config:
                if not ch_cfg.get("enabled", True):
                    continue
                if not self.should_bot_send_to_channel(ch_cfg):
                    continue
                cid = ch_cfg.get("channel_id")
                if not self.client.get_channel(cid):
                    print(f"   ❌ Канал {cid} не найден")
                    continue
                task = asyncio.create_task(self.channel_scheduler(ch_cfg))
                self.channel_tasks[cid] = task

        @self.client.event
        async def on_message(message):
            if message.author == self.client.user:
                return
            if message.author.bot or message.webhook_id:
                return
            if is_globally_ignored(message.author.id):
                return

            if isinstance(message.channel, discord.DMChannel):
                await self._handle_dm_autoreply(message)

        try:
            await self.client.start(self.token)
        except Exception as e:
            print(f'❌ Ошибка self-бота #{self.bot_index}: {e}')
            self.is_running = False
        finally:
            for t in self.channel_tasks.values():
                t.cancel()


# ===== ЗАПУСК =====
async def run_self_bot(cfg: dict, channels_config: List[Dict], total: int):
    instance = SelfBotInstance(cfg, channels_config, total)
    await instance.run()

async def main_async():
    print("=" * 70)
    print("🤖 Discord Self-Bots — 7 ботов, индивидуальные тексты")
    print("=" * 70)

    print("\n🔍 Обнаружение self-ботов...")
    self_bots = discover_self_bots()
    total = len(self_bots)
    if total == 0:
        print("\n❌ Не найдено ни одного self-бота.")
        print(f"   Добавь токены в {BASE_DIR / '.env'} или {BASE_DIR / 'env'}: DISCORD_SELF_TOKEN_1 ... DISCORD_SELF_TOKEN_7")
        return

    print(f"\n✅ Найдено self-ботов: {total}")

    config = load_global_config()
    channels_config = config.get("channels", [])
    if not channels_config:
        print("❌ Нет каналов в config.json")
        return
    print(f"📊 Каналов: {len(channels_config)}")

    print("\n" + "=" * 70)
    print("📋 КОМПОНЕНТЫ:")
    print("   📢 Отправка сообщений в каналы: ВКЛ")
    print("   💬 DM автоответ: ВКЛ")
    print(f"   🚫 Игнор-лист: {sorted(IGNORE_GLOBAL)}")
    print(f"   🤖 Self-ботов активно: {total} из 7")
    print("=" * 70)

    tasks = [
        asyncio.create_task(run_self_bot(cfg, channels_config, total))
        for cfg in self_bots
    ]
    await asyncio.gather(*tasks)

def main():
    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        print("\n👋 Остановлено")
    except Exception as e:
        print(f"❌ Ошибка: {e}")
        import traceback
        traceback.print_exc()
        time.sleep(60)

if __name__ == "__main__":
    main()