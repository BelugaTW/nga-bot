import logging
import random

import discord
from discord import app_commands
from discord.ext import commands

from bot_utils import BASE_DIR
from detection_settings import keyword_detection_enabled
from rule_settings import RuleSettings

logger = logging.getLogger(__name__)
DEFAULT_RESPONSES = {
    '法克': '真的完全法克',
    '全對': '全對',
    'cl3': '好',
    '發瘋': '嚴厲斥責',
    '我是同性戀': '我知道|感謝分享',
    '喔愛': '蝦米喜愛',
    '1257204103973568624': '是會誇我的好人|是作者好朋友',
    '1468930913684422795': 'hi|你好|叫你爹幹啥',
    '871271188817661992': '是福瑞|可能是福瑞|絕對是福瑞',
    '828766625406517248': '是旱災|絕對是旱災',
    '對的對的': '不對不對',
    '別這麼說': '別這麼說✋😭🤚',
    '原神牛逼': '不如鳴潮',
    '鳴潮牛逼': '不如原神',
    '這期神了': '這期拉了',
    '這期拉了': '這期神了',
}


class ResponseManager(commands.Cog):
    def __init__(self, bot, path=None):
        self.bot = bot
        self.rules = getattr(bot, 'response_rules', None) or RuleSettings(
            'response', DEFAULT_RESPONSES, path, BASE_DIR / 'auto_responses.json' if path is None else None)
        self.path = self.rules.path
        self.lock = self.rules.lock

    @property
    def responses(self):
        return self.rules.data['global']

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.content:
            return
        if not keyword_detection_enabled(self.bot, message):
            return
        for keyword, response in self.rules.effective(message.guild.id if message.guild else None).items():
            if keyword in message.content:
                try:
                    await message.channel.send(random.choice(response.split('|')),
                                               allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    logger.exception('自動回覆失敗')
                break

    @app_commands.command(name='list_msg', description='查看目前所有自動回覆關鍵字')
    async def list_msg(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        responses = self.rules.effective(interaction.guild_id)
        if not responses:
            await interaction.followup.send('目前沒有任何關鍵字。', ephemeral=True)
            return
        entries = list(responses.items())
        # Stay below Discord's 25-field and total embed character limits.
        embed = discord.Embed(title='自動回覆關鍵字清單', color=discord.Color.blue())
        for keyword, response in entries:
            name, value = keyword[:256], response[:1024]
            if len(embed.fields) == 25 or len(embed) + len(name) + len(value) > 5800:
                await interaction.followup.send(embed=embed, ephemeral=True)
                embed = discord.Embed(title='自動回覆關鍵字清單（續）', color=discord.Color.blue())
            embed.add_field(name=name, value=value, inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(ResponseManager(bot))
