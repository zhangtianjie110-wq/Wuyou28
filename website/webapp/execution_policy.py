"""Only verified business outcomes disarm an automatically running task."""

# Exact internal results, never keywords from a transport exception or receipt.
# Frozen deadline/principal limits are the task's saved stop-loss budget.
STOP_REASONS = {
    '已达到累计止损': 'loss',
    '已达到止损条件': 'loss',
    '已达到连续未中停止条件': 'loss',
    '已达到冻结平均间隔止损期限': 'loss',
    '已达到冻结平均间隔止损期限；未结算记录继续保留核对': 'loss',
    '已达到本次条件入场的新增本金上限': 'loss',
    '已达到本轮剩余投注次数上限': 'loss',
    '已达到投注上限': 'loss',
    '本轮已追满，已停止': 'loss',
    '组合全部关卡已命中，自动暂停': 'target',
    '本轮中奖，已停止': 'target',
    '已达到累计止盈': 'target',
    '已达到止盈条件': 'target',
    '已达到连续中奖停止条件': 'target',
    '已达到设置的投注次数': 'target',
    '加入的原轮次已结束或剩余次数已用尽，已停止': 'target',
    '当前可用余额不足，已停止': 'balance',
}


def stop_kind(note):
    return STOP_REASONS.get(note)
