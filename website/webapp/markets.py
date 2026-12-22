"""Selection capabilities of the website's current execution protocol."""
EXECUTABLE_SELECTIONS = frozenset(
    ['basic:'+key for key in ('big', 'small', 'odd', 'even')]
    + ['combo:'+key for key in ('big-odd', 'small-odd', 'big-even', 'small-even', 'big-edge', 'small-edge')]
    + ['shape:'+key for key in ('pair', 'straight', 'triple')]
    + ['sum:'+str(number) for number in range(28)]
    + ['tail:'+str(number) for number in range(10)]
)


def require_executable(selection):
    if not selection or any(item not in EXECUTABLE_SELECTIONS for item in selection):
        raise ValueError('此方案包含当前自动投注不支持的玩法，请改用大小单双、组合、对子/顺子/豹子、特码或尾数')
