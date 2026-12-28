import discord
from discord import app_commands
from discord.ext import commands

from bot_utils import owner_only


class DetectionChannels(commands.Cog):
    detection = app_commands.Group(name='detect_channel', description='設定自動回覆與計數的偵測頻道',
                                   guild_only=True)

    def __init__(self, bot):
        self.bot = bot

    async def change(self, interaction, channel, enabled):
        channel = channel or interaction.channel
        if (interaction.guild is None or not isinstance(channel, (discord.TextChannel, discord.Thread))
                or channel.guild.id != interaction.guild.id):
            await interaction.response.send_message('請選擇這個伺服器的文字頻道或討論串。', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        changed = await self.bot.detection_settings.set_enabled(interaction.guild.id, channel.id, enabled)
        if enabled:
            message = f'{channel.mention} 已啟用關鍵字自動回覆與 n 字計數。'
        else:
            message = f'{channel.mention} 已停用關鍵字自動回覆與 n 字計數。'
        if not changed:
            message += '（原本就是這個設定）'
        await interaction.followup.send(message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @detection.command(name='add', description='【擁有者】啟用偵測；未選頻道時使用目前頻道')
    @owner_only()
    async def add(self, interaction: discord.Interaction,
                  channel: discord.TextChannel | discord.Thread | None = None):
        await self.change(interaction, channel, True)

    @detection.command(name='remove', description='【擁有者】停用偵測；未選頻道時使用目前頻道')
    @owner_only()
    async def remove(self, interaction: discord.Interaction,
                     channel: discord.TextChannel | discord.Thread | None = None):
        await self.change(interaction, channel, False)

    @detection.command(name='list', description='【擁有者】查看這個伺服器已啟用的偵測頻道')
    @owner_only()
    async def list_channels(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message('這個指令只能在伺服器使用。', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        channels = self.bot.detection_settings.enabled_channels(interaction.guild.id)
        if not channels:
            await interaction.followup.send('尚未設定頻道，自動回覆與 n 字計數均不偵測。請用 /detect_channel add 啟用。',
                                            ephemeral=True)
            return
        for offset in range(0, len(channels), 50):
            message = '已啟用偵測的頻道：\n' + '\n'.join(f'<#{channel}>' for channel in channels[offset:offset + 50])
            await interaction.followup.send(message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(DetectionChannels(bot))
