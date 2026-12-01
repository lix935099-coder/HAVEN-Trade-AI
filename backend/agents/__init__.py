# backend/agents/__init__.py
"""
Agent 模块：BaseAgent 抽象类及各专业 Agent
"""

__all__ = ["BaseAgent"]


def __getattr__(name):
    if name == "BaseAgent":
        from .base import BaseAgent

        return BaseAgent
    raise AttributeError(name)
