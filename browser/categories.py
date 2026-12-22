# SPDX-License-Identifier: AGPL-3.0-or-later
"""Segment category and action type labels shared by the API browser UI."""
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class CategoryDefinition:
    label: str
    order: int


CATEGORY_DEFINITIONS = {
    'sponsor': CategoryDefinition('赞助/恰饭', 0),
    'intro': CategoryDefinition('过场/开场动画', 1),
    'outro': CategoryDefinition('鸣谢/结束画面', 2),
    'interaction': CategoryDefinition('三连/互动提醒', 3),
    'selfpromo': CategoryDefinition('无偿/自我推广', 4),
    'music_offtopic': CategoryDefinition('音乐: 非音乐部分', 5),
    'preview': CategoryDefinition('回顾/概要', 6),
    'poi_highlight': CategoryDefinition('精彩时刻/重点', 7),
    'filler': CategoryDefinition('离题闲聊/玩笑', 8),
    'exclusive_access': CategoryDefinition('独家访问/抢先体验', 9),
    'padding': CategoryDefinition('填充内容/前黑/后黑', 10),
    'jumpscare': CategoryDefinition('惊吓片段', 11),
    'aigc': CategoryDefinition('AIGC 内容', 12),
}

CATEGORY_LABELS = {name: definition.label for name, definition in CATEGORY_DEFINITIONS.items()}
# AIGC subcategories returned by the extension API. The group key is only a
# UI/filter entry; the API expects the subcategory IDs.
CATEGORY_GROUPS = {
    'aigc': ('aigc_voiceover', 'aigc_script', 'aigc_video', 'aigc_overall'),
}
# The leaderboard API accepts one category per request and rejects the `aigc`
# group key. Use the overall AIGC subcategory for the leaderboard filter.
LEADERBOARD_CATEGORY_API_VALUES = {
    'aigc': 'aigc_overall',
}
CATEGORY_CHOICES = tuple(
    (name, CATEGORY_DEFINITIONS[name].label)
    for name in sorted(CATEGORY_DEFINITIONS, key=lambda item: CATEGORY_DEFINITIONS[item].order)
)

ACTION_TYPE_DEFINITIONS = {
    'skip': '跳过',
    'mute': '静音',
    'full': '全视频标签',
    'poi': '高亮',
}
ACTION_TYPE_LABELS = dict(ACTION_TYPE_DEFINITIONS)
ACTION_TYPE_CHOICES = tuple(ACTION_TYPE_DEFINITIONS.items())


def normalize_category_key(value: str) -> str:
    """Map a group subcategory ID (e.g. aigc_overall) to its group key."""
    key = str(value or '')
    if key in CATEGORY_LABELS:
        return key
    for group in CATEGORY_GROUPS:
        if key.startswith(group + '_'):
            return group
    return key


def category_api_values(values: Iterable[str]) -> list[str]:
    """Expand category group keys into the subcategory IDs accepted by the API."""
    result: list[str] = []
    for value in values:
        key = normalize_category_key(value)
        for item in CATEGORY_GROUPS.get(key, (key,)):
            if item and item not in result:
                result.append(item)
    return result


def leaderboard_category_api_value(value: str) -> str:
    """Return the single category value accepted by the leaderboard API."""
    return LEADERBOARD_CATEGORY_API_VALUES.get(value, value)


def category_label(value: str) -> str:
    return CATEGORY_LABELS.get(normalize_category_key(value), value)


def action_type_label(value: str) -> str:
    return ACTION_TYPE_LABELS.get(value, value)
