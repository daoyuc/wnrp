# -*- coding: utf-8 -*-
"""共享常量（由 main_window 拆分生成）。"""
from core.config import IS_WIN
from core.i18n import t

APP_TITLE = t("Gearbox · PHP 版本管理器")

CLI_PREFIX = "CMD php" if IS_WIN else t("终端 php")
