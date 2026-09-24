import os
from typing import Any

import httpx
from nonebot.adapters.onebot.v11 import MessageSegment
from dotenv import load_dotenv
from nonebot import get_driver, on_command, on_message
from nonebot.adapters.onebot.v11 import Bot, Event, GroupMessageEvent, PrivateMessageEvent
from nonebot.rule import Rule
from nonebot.adapters import Message
from nonebot.params import CommandArg
from nonebot.log import logger

from fish_coins_bot.utils.ai_client import call_text_api
from fish_coins_bot.utils.image_utils import get_first_image_base64_and_mime
from fish_coins_bot.utils.admin_utils import parse_admin_ids


def is_private_chat(event) -> bool:
    return isinstance(event, PrivateMessageEvent)


def is_group_chat(event) -> bool:
    return isinstance(event, GroupMessageEvent)


reply_chat = on_command(
    "chat",
    rule=Rule(is_private_chat),
    aliases={"ai"},
    priority=10,
    block=True,
)

load_dotenv()


AI_IMAGE_URI = os.getenv("AI_IMAGE_URI")
AI_IMAGE_APIKEY = os.getenv("AI_IMAGE_APIKEY")
AI_REMOVE_TEXT_URI = os.getenv("AI_REMOVE_TEXT_URI")
AI_IMAGE_PROCESSING_EMOJI_ID = "128064"  # 👀
# 管理员 QQ 集合, 多个用英文逗号分隔; 留空则无人可用这些指令
ADMIN_IDS = parse_admin_ids(os.getenv("ADMIN_ID"))


async def set_image_processing_reaction(
    bot: Bot, message_id: int, enabled: bool
) -> None:
    """添加或移除生图指令的处理中表情；失败时不影响生图流程。"""
    try:
        await bot.call_api(
            "set_msg_emoji_like",
            message_id=message_id,
            emoji_id=AI_IMAGE_PROCESSING_EMOJI_ID,
            set=enabled,
        )
    except Exception as exc:
        action = "添加" if enabled else "移除"
        logger.warning(f"{action}生图处理中表情失败: {exc}")


@reply_chat.handle()
async def reply_chat_handle(bot: Bot, event: PrivateMessageEvent, args: Message = CommandArg()):
    user_id = str(event.sender.user_id)


    if user_id in ADMIN_IDS:
        if message := args.extract_plain_text():
            result = await call_text_api(message, user_id, log_tag="ai_chat")
            if result:
                await reply_chat.send(result)
            else:
                await reply_chat.send("接口请求失败，请稍后再试。")
        else:
            await reply_chat.send("请发送非空消息。")


def parse_image_command_prompt(text: str) -> str | None:
    """Match an image command at the start of text, respecting command prefixes."""
    text = text.lstrip()
    for start in sorted(get_driver().config.command_start, key=len, reverse=True):
        for command in ("images", "image"):
            prefix = f"{start}{command}"
            if text.startswith(prefix) and (
                len(text) == len(prefix) or text[len(prefix)].isspace()
            ):
                return text[len(prefix):].strip()
    return None


def replied_image_message(event: Event) -> Message | None:
    if not isinstance(event, GroupMessageEvent):
        return None
    reply = getattr(event, "reply", None)
    message = getattr(reply, "message", None)
    if message is not None and any(segment.type == "image" for segment in message):
        return message
    return None


def is_not_reply_image(event: Event) -> bool:
    return replied_image_message(event) is None


reply_image = on_command(
    "image",
    rule=Rule(is_group_chat) & Rule(is_not_reply_image),
    aliases={"images"},
    priority=10,
    block=True,
)


def image_first_command_prompt(event: Event) -> str | None:
    """Parse an image command when the image precedes the text in one message."""
    if not isinstance(event, GroupMessageEvent) or replied_image_message(event) is not None:
        return None
    segments = event.get_message()
    if not segments or segments[0].type != "image":
        return None
    return parse_image_command_prompt(segments.extract_plain_text())


def is_image_first_command(event: Event) -> bool:
    return image_first_command_prompt(event) is not None


reply_image_after_image = on_message(
    rule=Rule(is_image_first_command),
    priority=10,
    block=True,
)


def reply_image_command_prompt(event: Event) -> str | None:
    if replied_image_message(event) is None:
        return None
    return parse_image_command_prompt(event.get_plaintext())


def is_reply_image_command(event: Event) -> bool:
    return reply_image_command_prompt(event) is not None


reply_image_from_reply = on_message(
    rule=Rule(is_reply_image_command),
    priority=10,
    block=True,
)


async def call_image_api(message: str, user_id: str,img_base64: str,mime_type :str, retries: int = 3) -> Any | None:
    """
    调用 API，如果失败重试最多 retries 次。
    返回最终成功的 message，否则返回 None。
    """
    async with httpx.AsyncClient(timeout=70) as client:
        for attempt in range(retries):
            response: httpx.Response | None = None
            try:
                response = await client.post(
                    AI_IMAGE_URI,
                    json={
                        "message": message,
                        "memoryId": user_id,
                        "data": img_base64,
                        "mimeType": mime_type,
                    },
                    headers={
                        "X-API-KEY": AI_IMAGE_APIKEY,
                        "Content-Type": "application/json"
                    }
                )
                data = response.json()
                # 检查返回格式
                if data.get("code") == 200 and "data" in data and data["data"].get("data"):
                    return data["data"]["data"]
            except Exception as e:
                # 这里可以打印日志或记录错误
                logger.error(f"尝试第 {attempt+1} 次失败: {e}")
                if response is not None:
                    logger.error(f"解析 JSON 出错 response: {response.text}")
    return None


@reply_image.handle()
async def reply_image_handle(bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()):
    result = await make_image_reply(bot, event, args.extract_plain_text().strip())
    await reply_image.send(result)


@reply_image_after_image.handle()
async def reply_image_after_image_handle(bot: Bot, event: GroupMessageEvent):
    prompt = image_first_command_prompt(event)
    result = await make_image_reply(bot, event, prompt or "")
    await reply_image_after_image.send(result)


@reply_image_from_reply.handle()
async def reply_image_from_reply_handle(bot: Bot, event: GroupMessageEvent):
    prompt = reply_image_command_prompt(event)
    result = await make_image_reply(
        bot, event, prompt or "", image_message=replied_image_message(event)
    )
    await reply_image_from_reply.send(result)


async def make_image_reply(
    bot: Bot,
    event: GroupMessageEvent,
    message: str,
    image_message: Message | None = None,
) -> str | MessageSegment:
    user_id = str(event.sender.user_id)

    if message:
        logger.info(f"图片指令消息: user_id={user_id}, message_id={event.message_id}")

        source_message = image_message if image_message is not None else event.message
        img_base64, mime_type = await get_first_image_base64_and_mime(source_message)
        if any(segment.type == "image" for segment in source_message) and not img_base64:
            return "图片获取失败，请重新发送后再试。"

        logger.info(f"图片指令输入图片: base64_length={len(img_base64)}, mime_type={mime_type}")

        await set_image_processing_reaction(bot, event.message_id, True)
        try:
            result = await call_image_api(message, user_id, img_base64, mime_type)
        finally:
            await set_image_processing_reaction(bot, event.message_id, False)

        logger.info(f"图片指令结果: base64_length={len(result) if result else 0}")
        if result:
            return MessageSegment.image(f"base64://{result}")
        else:
            return "接口请求失败，请稍后再试。"
    else:
        return "请发送非空消息。"



remove_chat = on_command(
    "remove",
    rule=Rule(is_private_chat),
    aliases={"clear"},
    priority=10,
    block=True,
)

@remove_chat.handle()
async def remove_chat_handle(bot: Bot, event: PrivateMessageEvent, args: Message = CommandArg()):
    user_id = str(event.sender.user_id)


    if user_id in ADMIN_IDS:
        if message := args.extract_plain_text():
            result = await call_text_api(
                message, user_id, uri=AI_REMOVE_TEXT_URI, log_tag="ai_chat.remove"
            )
            if result:
                await remove_chat.send(result)
            else:
                await remove_chat.send("接口请求失败，请稍后再试。")
        else:
            await remove_chat.send("请发送非空消息。")
