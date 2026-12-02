"""兼容入口：印台网页服务实现位于 :mod:`reprint.server`。"""
from reprint.server import (
    PressRequestHandler,
    _PressServer,
    dispatch_press,
    make_press_server,
)

__all__ = ['make_press_server', 'dispatch_press', 'PressRequestHandler', '_PressServer']
