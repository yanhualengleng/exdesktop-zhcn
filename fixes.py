"""Placeholder fixes for keys whose official translation lost or renamed a tag.

ValueParser drops the entire key when a tag is unknown or missing, so these
keys would silently render English. Each fix restores the exact tag set the
English original declares.
"""
import re

FIXES = {
    # en: {from} added {user}      zh had {users}, which is not a valid tag here
    'lng_action_add_user': '{from} 添加了 {user}',

    # en: If your bid leaves the top {count}, ...
    'lng_auction_about_bid_about#one':
        '如果你的出价被挤出前 {count} 名，将自动进入下一轮。',
    'lng_auction_about_bid_about#other':
        '如果你的出价被挤出前 {count} 名，将自动进入下一轮。',

    # en: ... assigned by the department of the government of your country
    'lng_factcheck_about':
        '此澄清由 Telegram 指派的事实核查机构就你所在国家（{country}）政府相关部门提供。',
    'lng_factcheck_bottom':
        '此澄清由 Telegram 指派的事实核查机构就你所在国家（{country}）政府相关部门提供。',

    # en: Send to {user}
    'lng_wallet_send_user_title': '转账给 {user}',
}

TAG_RE = re.compile(r'\{([^{}]*)\}')


def apply_fixes(entries):
    """entries: dict key -> value (real characters). Returns number applied."""
    applied = 0
    for key, value in FIXES.items():
        if key in entries:
            entries[key] = value
            applied += 1
    return applied
