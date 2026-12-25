class RedactCancelled(Exception):
    """用户主动取消或退出任务时抛出，用于立即中断各层循环与重试。"""
