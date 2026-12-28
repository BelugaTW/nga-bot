import asyncio
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands
from detection_settings import keyword_detection_enabled
from rule_settings import RuleSettings
from keyword_matching import build_pattern, count_words as match_words, normalize_weights

logger = logging.getLogger(__name__)
NWORDS_WEIGHTS = {
    'nigger': 1,
    'nigga': 1,
    '黑鬼': 1,
    '黑奴': 1,
    'diddy': 2,
    'epstein': 7,
    'sybau': 3,
    'niga': 1,
    'n1gga': 1,
    '幹你娘': 2,
    '黑人': 1,
    '黑鬼吃西瓜': 5,
    '閉嘴': 1,
    '三小': 1,
    '靠北': 1,
    '你媽死了': 4,
    '林秉諺': 69,
    'gay': 1,
    '你媽炸了': 4,
    '你全家死了': 5,
    '尼哥': 1,
    '尼哥吃西瓜': 5,
    '家人死完': 5,
    '全家死完': 5,
    '全家死了': 5,
    '你全家死完': 5,
}


def count_words(content, weights=None, compiled=None):
    return match_words(content, NWORDS_WEIGHTS if weights is None else weights, compiled)


class LeaderboardView(discord.ui.View):
    def __init__(self, bot, page=1, per_page=10):
        super().__init__(timeout=60)
        self.bot = bot
        self.page = page
        self.per_page = per_page
        self.lock = asyncio.Lock()

    async def get_page_embed(self, page):
        if self.bot.db is None:
            raise RuntimeError('資料庫目前不可用，請稍後再試。')
        offset = (page - 1) * self.per_page
        rows = await self.bot.db.fetch(
            'SELECT user_id, count FROM nword_stats ORDER BY count DESC, user_id ASC LIMIT $1 OFFSET $2',
            self.per_page, offset,
        )
        if not rows and page > 1:
            return None
        embed = discord.Embed(title=f'計數排行榜（第 {page} 頁）', color=discord.Color.gold())
        # Mentions render names without waiting for a separate HTTP request per user.
        embed.description = '\n'.join(
            f"{rank}. <@{row['user_id']}>：`{row['count']:,}` 次"
            for rank, row in enumerate(rows, 1 + offset)
        ) or '暫無資料'
        return embed

    async def change_page(self, interaction, delta):
        await interaction.response.defer()
        async with self.lock:
            target = self.page + delta
            if target < 1:
                await interaction.followup.send('已經是第一頁了。', ephemeral=True)
                return
            try:
                embed = await self.get_page_embed(target)
            except Exception:
                logger.exception('排行榜翻頁失敗')
                await interaction.followup.send('資料庫目前不可用，請稍後再試。', ephemeral=True)
                return
            if embed is None:
                await interaction.followup.send('沒有下一頁了。', ephemeral=True)
                return
            await interaction.edit_original_response(embed=embed, view=self,
                                                      allowed_mentions=discord.AllowedMentions.none())
            self.page = target

    @discord.ui.button(label='上一頁', style=discord.ButtonStyle.gray)
    async def prev_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.change_page(interaction, -1)

    @discord.ui.button(label='下一頁', style=discord.ButtonStyle.gray)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.change_page(interaction, 1)


class WordCounter(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.rules = getattr(bot, 'keyword_rules', None) or RuleSettings('keyword', NWORDS_WEIGHTS)
        self.NWORDS_WEIGHTS = self.rules.data['global']
        self.pattern_cache = {}
        self.unavailable_notice = {}

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.content:
            return
        if not keyword_detection_enabled(self.bot, message):
            return
        guild_id = message.guild.id if message.guild else None
        weights = self.rules.effective(guild_id)
        cache = self.pattern_cache.get(guild_id)
        if cache is None or cache[0] is not self.rules.data:
            cache = (self.rules.data, build_pattern(normalize_weights(weights)))
            self.pattern_cache[guild_id] = cache
        found_count = count_words(message.content, weights, cache[1])
        if not found_count:
            return
        try:
            if self.bot.db is None:
                raise RuntimeError('Database unavailable')
            new_total = await self.bot.db.fetchval(
                'INSERT INTO nword_stats (user_id, count) VALUES ($1, $2) '
                'ON CONFLICT (user_id) DO UPDATE SET count = nword_stats.count + $2 RETURNING count',
                message.author.id, found_count,
            )
        except Exception:
            logger.exception('計數保存失敗')
            now = time.monotonic()
            if now - self.unavailable_notice.get(message.channel.id, float('-inf')) >= 60:
                self.unavailable_notice[message.channel.id] = now
                try:
                    await message.channel.send('資料庫目前不可用，這則訊息的計數未保存。')
                except discord.HTTPException:
                    logger.exception('無法發送資料庫狀態通知')
            return
        try:
            await message.channel.send(
                f'{message.author.mention} 請不要說n字！你已經說了 **{new_total:,}** 次',
                allowed_mentions=discord.AllowedMentions(users=[message.author]),
            )
        except discord.HTTPException:
            logger.exception('計數已保存，但通知發送失敗')

    @app_commands.command(name='leaderboard', description='查看計數排行榜（所有伺服器共用）')
    async def leaderboard(self, interaction: discord.Interaction):
        if self.bot.db is None:
            await interaction.response.send_message('資料庫目前不可用，正在定期重試。', ephemeral=True)
            return
        await interaction.response.defer()
        view = LeaderboardView(self.bot)
        try:
            embed = await view.get_page_embed(1)
        except Exception:
            logger.exception('排行榜查詢失敗')
            await interaction.followup.send('排行榜查詢失敗，請稍後再試。', ephemeral=True)
            return
        await interaction.followup.send(embed=embed, view=view,
                                        allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(WordCounter(bot))
