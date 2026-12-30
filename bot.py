from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections import defaultdict
from pathlib import Path

import discord
import wavelink
from discord.ext import commands
from discord.http import Route

import config

logging.basicConfig(
    level=config.LOG_LEVEL.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("arabic-music-bot")
ACCENT = discord.Color.from_rgb(139, 0, 0)
MAX_PLAYLIST_TRACKS = 50
DATA_DIR = Path(__file__).resolve().with_name("data")
DATA_DIR.mkdir(parents=True, exist_ok=True)
HOME_FILE = DATA_DIR / "home_channels.json"
MUSIC_ICON_FILE = Path(__file__).resolve().with_name("music_note_icon.png")
STATS_FILE = DATA_DIR / "play_stats.json"
VOLUME_STEP = 10

# ID الشخص اللي يقدر يغيّر صورة البوت والبنر فقط (استبدله بالـ ID الحقيقي)
IMAGE_CHANGER_ID = 1220803248164831262


def format_duration(milliseconds: int | None) -> str:
    if not milliseconds:
        return "مباشر"
    total_seconds = max(0, milliseconds // 1000)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def progress_bar(position_ms: int, duration_ms: int, width: int = 14) -> str:
    if duration_ms <= 0:
        return "LIVE"
    ratio = max(0.0, min(1.0, position_ms / duration_ms))
    filled = min(width, int(ratio * width))
    return f"`{'━' * filled}●{'─' * (width - filled)}`"


def artwork_for(track: wavelink.Playable) -> str | None:
    if track.artwork:
        return track.artwork
    if track.source == "youtube" and track.identifier:
        return f"https://i.ytimg.com/vi/{track.identifier}/hqdefault.jpg"
    return None


def stop_embed(track: wavelink.Playable | None) -> discord.Embed:
    embed = discord.Embed(title="⏹️ تم الإيقاف", color=ACCENT)
    if track is not None:
        embed.description = discord.utils.escape_markdown(track.title)
        artwork = artwork_for(track)
        if artwork:
            embed.set_thumbnail(url=artwork)
    return embed


class MusicPanel(discord.ui.LayoutView):
    """Single Components V2 card: playback details and interactive controls inside one container."""

    def __init__(self, bot: "MusicBot", player: wavelink.Player | None = None) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.player = player

        track = player.current if player is not None else None
        volume = player.volume if player is not None else config.VOLUME
        queue_count = len(player.queue) if player is not None else 0
        queued_tracks = list(player.queue) if player is not None else []
        next_track = queued_tracks[0] if queued_tracks else None
        if track is None:
            heading = "## Now Playing ♪\nبانتظار الأغنية التالية"
            metadata = f"**Duration: --  •  vol: {volume}%**"
            author = "مشغّل الأغاني"
            requester = ""
            progress = "`────────────────`"
        else:
            safe_title = discord.utils.escape_markdown(track.title)
            title_link = f"[{safe_title}]({track.uri})" if track.uri else safe_title
            heading = f"## Now Playing ♪\n### {title_link}"
            paused = "  •  متوقف مؤقتاً" if player.paused else ""
            metadata = f"**Duration: {format_duration(track.length)}  •  vol: {volume}%{paused}**"
            author = discord.utils.escape_markdown(track.author)
            position = int(getattr(player, "position", 0) or 0)
            duration = int(track.length or 0)
            progress = f"{progress_bar(position, duration)}  {format_duration(position)} / {format_duration(duration)}"
            requester_id = dict(track.extras).get("requester_id")
            requester_member = player.guild.get_member(int(requester_id)) if requester_id and player.guild else None
            requester = f" • طلبها {discord.utils.escape_markdown(requester_member.display_name)}" if requester_member else ""

        if next_track is not None:
            next_title = discord.utils.escape_markdown(next_track.title)
            next_line = f"**التالي:** {f'[{next_title}]({next_track.uri})' if next_track.uri else next_title}"
        else:
            next_line = "**التالي:** لا توجد أغنية بالطابور"

        stats = getattr(bot, "play_stats", {})
        top_play = max(stats.values(), key=lambda item: item.get("plays", 0), default=None)
        stats_line = (
            f"**الأكثر تشغيلًا:** {discord.utils.escape_markdown(top_play['title'])} · {top_play['plays']} مرة"
            if top_play else "**الأكثر تشغيلًا:** ستظهر الإحصائيات بعد تشغيل الأغاني"
        )

        top_row = discord.ui.ActionRow()
        self._add_button(top_row, "السابق", "music:previous", self.previous_button)
        self._add_button(top_row, "إيقاف", "music:pause", self.pause_button)
        self._add_button(top_row, "تخطي", "music:skip", self.skip_button)

        bottom_row = discord.ui.ActionRow()
        self._add_button(bottom_row, "صوت −", "music:vol_down", self.volume_down_button)
        self._add_button(bottom_row, "مفضلة", "music:favorite", self.favorite_button)
        self._add_button(bottom_row, "صوت +", "music:vol_up", self.volume_up_button)

        queue_row = discord.ui.ActionRow()
        queue_button = discord.ui.Button(
            label=f"عرض الطابور · {queue_count} أغنية",
            style=discord.ButtonStyle.danger,
            custom_id="music:queue",
        )
        queue_button.callback = self.queue_button
        queue_row.add_item(queue_button)

        content = [
            discord.ui.TextDisplay("Now Playing ♪"),
            discord.ui.Section(
                discord.ui.TextDisplay(heading + "\n" + metadata + "\n" + progress),
                accessory=discord.ui.Thumbnail("attachment://music_note_icon.png"),
            ),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"**{author}**{requester}  •  {queue_count} أغنية في الطابور"),
            discord.ui.TextDisplay(next_line),
            discord.ui.TextDisplay(stats_line),
            top_row,
            bottom_row,
            queue_row,
        ]
        self.add_item(discord.ui.Container(*content, accent_color=ACCENT))

    @staticmethod
    def _add_button(row: discord.ui.ActionRow, label: str, custom_id: str, callback) -> None:
        button = discord.ui.Button(label=label, style=discord.ButtonStyle.danger, custom_id=custom_id)
        button.callback = callback
        row.add_item(button)

    async def _player_for(self, interaction: discord.Interaction) -> wavelink.Player | None:
        await interaction.response.defer(ephemeral=True)
        if interaction.guild is None:
            await interaction.followup.send("هذه الأزرار تعمل داخل السيرفر فقط.", ephemeral=True)
            return None
        player = interaction.guild.voice_client
        if not isinstance(player, wavelink.Player) or not player.connected:
            await interaction.followup.send("البوت غير متصل بالغرفة الصوتية حالياً.", ephemeral=True)
            return None
        voice_state = getattr(interaction.user, "voice", None)
        if voice_state is None or voice_state.channel is None or voice_state.channel.id != player.channel.id:
            await interaction.followup.send("ادخل نفس الغرفة الصوتية أولاً.", ephemeral=True)
            return None
        return player

    async def _ack(self, interaction: discord.Interaction, text: str) -> None:
        await interaction.followup.send(text, ephemeral=True)

    async def previous_button(self, interaction: discord.Interaction) -> None:
        player = await self._player_for(interaction)
        if player is None:
            return
        history = getattr(player.queue, "history", None)
        if history is None or history.is_empty:
            await self._ack(interaction, "ما في أغنية سابقة.")
            return
        prev = history.get()
        if player.current is not None:
            player.queue.put_at(0, player.current)
        await player.play(prev)
        await self._ack(interaction, "رجعت للأغنية السابقة.")

    async def pause_button(self, interaction: discord.Interaction) -> None:
        player = await self._player_for(interaction)
        if player is None:
            return
        if player.current is None:
            await self._ack(interaction, "ما في أغنية شغالة حالياً.")
            return
        await player.pause(not player.paused)
        await self.bot.refresh_panel(player)
        await self._ack(interaction, "متوقف مؤقتاً." if player.paused else "تم الاستئناف.")

    async def skip_button(self, interaction: discord.Interaction) -> None:
        player = await self._player_for(interaction)
        if player is None:
            return
        if player.current is None:
            await self._ack(interaction, "ما في أغنية شغالة حالياً.")
            return
        await player.skip()
        await self._ack(interaction, "تم تخطي الأغنية.")

    async def volume_down_button(self, interaction: discord.Interaction) -> None:
        player = await self._player_for(interaction)
        if player is None:
            return
        new_volume = max(0, player.volume - VOLUME_STEP)
        await player.set_volume(new_volume)
        await self.bot.refresh_panel(player)
        await self._ack(interaction, f"الصوت: {new_volume}%")

    async def volume_up_button(self, interaction: discord.Interaction) -> None:
        player = await self._player_for(interaction)
        if player is None:
            return
        new_volume = min(100, player.volume + VOLUME_STEP)
        await player.set_volume(new_volume)
        await self.bot.refresh_panel(player)
        await self._ack(interaction, f"الصوت: {new_volume}%")

    async def favorite_button(self, interaction: discord.Interaction) -> None:
        player = await self._player_for(interaction)
        if player is None:
            return
        if player.current is None:
            await self._ack(interaction, "ما في أغنية شغالة حالياً.")
            return
        try:
            await interaction.user.send(
                f"❤️ الأغنية المفضلة: **{discord.utils.escape_markdown(player.current.title)}**\n"
                f"{player.current.uri or ''}"
            )
            await self._ack(interaction, "انحفظت في الخاص.")
        except discord.HTTPException:
            await self._ack(interaction, "ما قدرت أرسل لك الرسالة الخاصة. تأكد أن الخاص مفتوح.")

    async def queue_button(self, interaction: discord.Interaction) -> None:
        player = await self._player_for(interaction)
        if player is None:
            return
        tracks = list(player.queue)
        if not tracks:
            await self._ack(interaction, "الطابور فاضي حالياً.")
            return
        lines = [
            f"**{index}.** {discord.utils.escape_markdown(track.title)}"
            for index, track in enumerate(tracks[:15], start=1)
        ]
        if len(tracks) > 15:
            lines.append(f"… وباقي {len(tracks) - 15} أغنية")
        await self._ack(interaction, "📜 **الأغاني في الطابور:**\n" + "\n".join(lines))

class MusicBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="$", intents=intents, help_command=None)
        self.panel_targets: dict[int, int] = {}
        self.panel_messages: dict[int, discord.PartialMessage] = {}
        self.guild_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.panel_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.progress_tasks: dict[int, asyncio.Task] = {}
        self.play_stats: dict[str, dict[str, int | str]] = self.load_play_stats()
        self.auto_voice_ids = set(config.AUTO_VOICE_CHANNEL_IDS)
        self.home_channels: dict[int, int] = self.load_home_channels()

    # ---------- حفظ غرفة البقاء ----------
    def load_home_channels(self) -> dict[int, int]:
        try:
            raw = json.loads(HOME_FILE.read_text(encoding="utf-8"))
            return {int(k): int(v) for k, v in raw.items()}
        except (FileNotFoundError, ValueError, json.JSONDecodeError):
            return {}

    def save_home_channels(self) -> None:
        data = {str(k): v for k, v in self.home_channels.items()}
        HOME_FILE.write_text(json.dumps(data), encoding="utf-8")

    def load_play_stats(self) -> dict[str, dict[str, int | str]]:
        try:
            raw = json.loads(STATS_FILE.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def save_play_stats(self) -> None:
        STATS_FILE.write_text(json.dumps(self.play_stats, ensure_ascii=False, indent=2), encoding="utf-8")

    def start_progress_updates(self, player: wavelink.Player) -> None:
        guild = player.guild
        if guild is None:
            return
        previous = self.progress_tasks.get(guild.id)
        if previous is not None and not previous.done():
            previous.cancel()
        self.progress_tasks[guild.id] = asyncio.create_task(self._progress_panel_loop(player))

    async def _progress_panel_loop(self, player: wavelink.Player) -> None:
        guild = player.guild
        if guild is None:
            return
        try:
            while player.connected and player.current is not None:
                await asyncio.sleep(15)
                if player.connected and player.current is not None:
                    await self.refresh_panel(player)
        except asyncio.CancelledError:
            raise
        finally:
            task = asyncio.current_task()
            if self.progress_tasks.get(guild.id) is task:
                self.progress_tasks.pop(guild.id, None)

    # ---------- اتصال موحّد بالغرفة (يعطّل autoplay ويثبّت وضع الطابور) ----------
    async def connect_to(self, channel: discord.VoiceChannel) -> wavelink.Player:
        player: wavelink.Player = await channel.connect(cls=wavelink.Player, self_deaf=True)
        if hasattr(wavelink, "AutoPlayMode") and hasattr(player, "autoplay"):
            player.autoplay = wavelink.AutoPlayMode.disabled
        if hasattr(wavelink, "QueueMode") and hasattr(player.queue, "mode"):
            player.queue.mode = wavelink.QueueMode.normal
        return player

    async def setup_hook(self) -> None:
        self.add_view(MusicPanel(self))
        node = wavelink.Node(
            identifier="cloudewave",
            uri=config.LAVALINK_URI,
            password=config.LAVALINK_PASSWORD,
            retries=None,
            inactive_player_timeout=None,
        )
        await wavelink.Pool.connect(client=self, nodes=[node])
        log.info("Connecting to the configured Lavalink node.")

    async def on_ready(self) -> None:
        log.info("Logged in as %s (%s)", self.user, self.user.id if self.user else "?")
        await self.change_presence(
            activity=discord.Streaming(name="Music Live", url="https://www.twitch.tv/discord")
        )
        await self.join_configured_voice_channels()

    async def on_wavelink_node_ready(self, payload: wavelink.NodeReadyEventPayload) -> None:
        log.info("Lavalink node is ready: %s", payload.node.identifier)

    async def on_wavelink_node_disconnected(self, payload: wavelink.NodeDisconnectedEventPayload) -> None:
        log.warning("Lavalink disconnected; Wavelink will try to reconnect: %s", payload.node.identifier)

    async def join_configured_voice_channels(self) -> None:
        channel_ids = set(self.auto_voice_ids) | set(self.home_channels.values())
        for channel_id in channel_ids:
            channel = self.get_channel(channel_id)
            if not isinstance(channel, discord.VoiceChannel):
                log.warning("معرّف القناة الصوتية غير موجود أو ليس قناة صوتية: %s", channel_id)
                continue
            current = channel.guild.voice_client
            if isinstance(current, wavelink.Player) and current.connected:
                continue
            try:
                await self.connect_to(channel)
                log.info("Joined configured voice channel %s in %s", channel.name, channel.guild.name)
            except Exception:
                log.exception("فشل دخول القناة الصوتية %s", channel_id)

    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if self.user is None or member.id != self.user.id:
            return
        if after.channel is not None:
            return
        channel_id = self.home_channels.get(member.guild.id)
        if channel_id is None:
            return
        await asyncio.sleep(3)
        guild = member.guild
        current = guild.voice_client
        if isinstance(current, wavelink.Player) and current.connected:
            return
        channel = self.get_channel(channel_id)
        if not isinstance(channel, discord.VoiceChannel):
            return
        try:
            if current is not None:
                try:
                    await current.disconnect(force=True)
                except Exception:
                    pass
            await self.connect_to(channel)
            log.info("Rejoined home voice channel %s in %s", channel.name, guild.name)
        except Exception:
            log.exception("فشل الرجوع للقناة الصوتية %s", channel_id)

    async def on_wavelink_track_start(self, payload: wavelink.TrackStartEventPayload) -> None:
        player = payload.player
        if player is None:
            return
        track = player.current or payload.track
        if track is not None:
            key = str(track.identifier or track.uri or track.title)
            entry = self.play_stats.setdefault(key, {"title": str(track.title), "plays": 0})
            entry["title"] = str(track.title)
            entry["plays"] = int(entry.get("plays", 0)) + 1
            self.save_play_stats()
        await self.refresh_panel(player, new_message=True)
        self.start_progress_updates(player)

    async def on_wavelink_track_end(self, payload: wavelink.TrackEndEventPayload) -> None:
        player = payload.player
        if player is None:
            return
        # "replaced" يعني أغنية جت مكان الحالية (مثل زر السابق)، ما نبدأ تشغيل ثاني
        # "cleanup" يعني البوت يطلع من الغرفة، ما نبدأ شي
        reason = str(getattr(payload, "reason", "")).lower()
        if "replaced" in reason or "cleanup" in reason:
            return
        # الانتهاء الطبيعي، والتخطي، والإيقاف اليدوي: تبدأ الأغنية اللي بعدها إذا فيه طابور
        await asyncio.sleep(0.2)
        await self.start_next(player)

    async def on_wavelink_track_exception(self, payload: wavelink.TrackExceptionEventPayload) -> None:
        log.warning("Track failed: %s — %s", payload.track.title, payload.exception)

    # ---------- الرسائل: فقط من شات الغرفة الصوتية ----------
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        if not isinstance(message.channel, discord.VoiceChannel):
            return

        content = message.content.strip()
        mention_summon = False
        if self.user is not None:
            mention_tokens = (f"<@{self.user.id}>", f"<@!{self.user.id}>")
            without_bot_mention = content
            has_bot_mention = any(user.id == self.user.id for user in message.mentions)
            for token in mention_tokens:
                if token in without_bot_mention:
                    without_bot_mention = without_bot_mention.replace(token, "", 1)
                    has_bot_mention = True
            for user in message.mentions:
                without_bot_mention = without_bot_mention.replace(f"<@{user.id}>", "", 1)
                without_bot_mention = without_bot_mention.replace(f"<@!{user.id}>", "", 1)
            mention_summon = has_bot_mention and without_bot_mention.strip().lower() == "c"
            bot_names = {self.user.name, getattr(self.user, "global_name", None)}
            guild_bot = message.guild.me
            if guild_bot is not None:
                bot_names.add(guild_bot.display_name)
            normalized = content.casefold()
            mention_summon = mention_summon or any(
                name and normalized in (f"@{name.casefold()} c", f"c @{name.casefold()}")
                for name in bot_names
            )

        if content == "$c" or mention_summon:
            log.info("Summon command received in voice channel %s", message.channel.id)
            await self.handle_summon(message)
            return

        player = message.guild.voice_client
        if (
            not isinstance(player, wavelink.Player)
            or not player.connected
            or player.channel.id != message.channel.id
        ):
            return

        if content == "@p" or content.startswith("@p "):
            await self.handle_image_change(message, "avatar")
        elif content == "@v" or content.startswith("@v "):
            await self.handle_image_change(message, "banner")
        elif content == "س":
            await self.handle_stop(message)
        elif content == "ش" or content.startswith("ش "):
            await self.handle_play(message, content[1:])

    # ---------- منطق مشترك ----------
    async def player_for_message(self, message: discord.Message) -> wavelink.Player | None:
        if message.guild is None:
            return None
        voice_state = getattr(message.author, "voice", None)
        if voice_state is None or voice_state.channel is None:
            await message.reply("ادخل الغرفة الصوتية أولاً.", mention_author=False)
            return None
        if voice_state.channel.id != message.channel.id:
            await message.reply("ادخل نفس الغرفة الصوتية اللي فيها هذا الشات.", mention_author=False)
            return None

        channel = message.channel
        player = message.guild.voice_client
        if player is None:
            try:
                player = await self.connect_to(channel)
            except (discord.Forbidden, discord.HTTPException, wavelink.WavelinkException):
                await message.reply("ما قدرت أدخل الغرفة. تأكد من صلاحيات الاتصال والتحدث.", mention_author=False)
                return None
        elif not isinstance(player, wavelink.Player):
            await message.reply("في اتصال صوتي آخر شغال على السيرفر.", mention_author=False)
            return None
        elif not player.connected:
            try:
                await self.connect_to(channel)
            except Exception:
                await message.reply("تعذر إعادة الاتصال بالغرفة الصوتية حالياً.", mention_author=False)
                return None
            player = message.guild.voice_client

        if not isinstance(player, wavelink.Player) or player.channel.id != channel.id:
            await message.reply("البوت موجود بغرفة ثانية.", mention_author=False)
            return None
        return player

    async def stop_current(self, player: wavelink.Player) -> bool:
        # يوقف الأغنية الحالية فقط ولا يمسح الطابور.
        # الأغنية اللي بعدها (إذا فيه) تبدأ تلقائياً من on_wavelink_track_end
        if player.current is None:
            return False
        await player.stop()
        return True

    async def handle_play(self, message: discord.Message, query: str) -> None:
        query = query.strip()
        if not query:
            await message.reply("اكتب `ش` وبعدها اسم الأغنية أو رابط YouTube.", mention_author=False)
            return
        player = await self.player_for_message(message)
        if player is None or message.guild is None:
            return
        self.panel_targets[message.guild.id] = message.channel.id

        try:
            search = query if query.startswith(("https://", "http://")) else f"ytsearch:{query}"
            result = await wavelink.Pool.fetch_tracks(search)
        except Exception:
            log.exception("Lavalink search/load failed for %r", query)
            await message.channel.send("ما قدرت أجيب الأغنية من خادم الصوت. جرّب رابط YouTube أو اسم ثاني.", delete_after=10)
            return
        if not result:
            await message.channel.send("ما لقيت نتيجة. جرّب اسم أو رابط YouTube ثاني.", delete_after=10)
            return

        if isinstance(result, wavelink.Playlist):
            tracks = list(result.tracks)[:MAX_PLAYLIST_TRACKS]
        else:
            tracks = list(result[:1])
        for track in tracks:
            track.extras = {**dict(track.extras), "requester_id": message.author.id}
            await player.queue.put_wait(track)

        if player.volume != config.VOLUME:
            await player.set_volume(config.VOLUME)

        # إذا ما في شي شغال تبدأ الأغنية، وإذا فيه شي شغال تنتظر في الطابور
        started = await self.start_next(player)
        if not started:
            await self.refresh_panel(player)

    async def handle_stop(self, message: discord.Message) -> None:
        player = await self.player_for_message(message)
        if player is None:
            return
        last_track = player.current
        stopped = await self.stop_current(player)
        if not stopped:
            await message.channel.send("ما في أغنية شغالة حالياً.", delete_after=10)
            return
        await message.channel.send(embed=stop_embed(last_track))

    async def handle_summon(self, message: discord.Message) -> None:
        if message.guild is None:
            return
        voice_state = getattr(message.author, "voice", None)
        if voice_state is None or voice_state.channel is None:
            await message.reply("ادخل الغرفة الصوتية أولاً.", mention_author=False)
            return
        if voice_state.channel.id != message.channel.id:
            await message.reply("ادخل نفس الغرفة الصوتية اللي فيها هذا الشات.", mention_author=False)
            return

        channel = voice_state.channel
        guild = message.guild
        current = guild.voice_client
        try:
            if isinstance(current, wavelink.Player) and current.connected:
                if current.channel.id != channel.id:
                    await current.move_to(channel)
            else:
                if current is not None:
                    try:
                        await current.disconnect(force=True)
                    except Exception:
                        pass
                await self.connect_to(channel)
        except Exception:
            log.exception("فشل دخول القناة الصوتية %s", channel.id)
            await message.reply("ما قدرت أدخل الغرفة. تأكد من صلاحيات الاتصال والتحدث.", mention_author=False)
            return

        self.home_channels[guild.id] = channel.id
        self.save_home_channels()
        await message.reply("جيت للغرفة، وبضل فيها حتى لو طلعت أو أعدت التشغيل.", mention_author=False)

    async def handle_image_change(self, message: discord.Message, field: str) -> None:
        if message.author.id != IMAGE_CHANGER_ID:
            await message.reply("ما عندك صلاحية تغيير صورة البوت.", mention_author=False)
            return

        images = [
            a for a in message.attachments
            if (a.content_type or "").startswith("image/")
            or a.filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif"))
        ]
        if not images:
            await message.reply("أرفق صورة مع الأمر.", mention_author=False)
            return

        attachment = images[0]
        name = attachment.filename.lower()
        mime = "image/gif" if name.endswith(".gif") else "image/png" if name.endswith(".png") else "image/jpeg"
        data = await attachment.read()
        payload = {field: f"data:{mime};base64,{base64.b64encode(data).decode()}"}

        label = "الصورة" if field == "avatar" else "البنر"
        try:
            await self.http.request(Route("PATCH", "/users/@me"), json=payload)
        except discord.HTTPException as exc:
            log.exception("فشل تغيير %s", label)
            await message.reply(f"ما قدرت أغيّر {label}: {exc.text or exc}", mention_author=False)
            return
        await message.reply(f"تم تغيير {label} للبوت.", mention_author=False)

    # ---------- لوحة التحكم ----------
    async def refresh_panel(self, player: wavelink.Player, new_message: bool = False) -> None:
        guild = player.guild
        if guild is None:
            return
        async with self.panel_locks[guild.id]:
            channel_id = self.panel_targets.get(guild.id)
            if channel_id is None:
                return
            view = MusicPanel(self, player)

            if not new_message:
                partial = self.panel_messages.get(guild.id)
                if partial is not None:
                    try:
                        await partial.edit(
                            content=None,
                            embed=None,
                            view=view,
                            attachments=[discord.File(MUSIC_ICON_FILE, filename="music_note_icon.png")]
                            if MUSIC_ICON_FILE.exists() else [],
                        )
                        return
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        self.panel_messages.pop(guild.id, None)

            channel = self.get_channel(channel_id)
            if channel is None:
                try:
                    channel = await self.fetch_channel(channel_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    return
            if not isinstance(channel, (discord.VoiceChannel, discord.TextChannel, discord.Thread)):
                return
            try:
                message = await channel.send(
                    view=view,
                    file=discord.File(MUSIC_ICON_FILE, filename="music_note_icon.png")
                    if MUSIC_ICON_FILE.exists() else None,
                )
                self.panel_messages[guild.id] = discord.PartialMessage(channel=channel, id=message.id)
            except (discord.Forbidden, discord.HTTPException):
                log.exception("تعذر إرسال لوحة الأغنية في القناة %s", channel_id)

    async def start_next(self, player: wavelink.Player) -> bool:
        # يشغّل أول أغنية في الطابور إذا ما في شي شغال. يرجع True إذا بدأ تشغيل
        guild = player.guild
        if guild is None:
            return False
        async with self.guild_locks[guild.id]:
            if not player.connected:
                return False
            if player.current is not None or getattr(player, "playing", False):
                return False
            if player.queue.is_empty:
                await self.refresh_panel(player)
                return False
            track = player.queue.get()
            try:
                await player.play(track)
                return True
            except Exception:
                log.exception("تعذر تشغيل الأغنية: %s", track.title)
                if not player.queue.is_empty:
                    asyncio.create_task(self.start_next(player))
                return False


bot = MusicBot()


if __name__ == "__main__":
    if not config.DISCORD_TOKEN.strip() or config.DISCORD_TOKEN == "PASTE_YOUR_DISCORD_BOT_TOKEN_HERE":
        raise SystemExit("ضع توكن البوت في config.py أولاً.")
    bot.run(config.DISCORD_TOKEN.strip(), log_handler=None)
