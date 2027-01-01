"""
主动对话管理器 - Proactive Chat Manager

负责管理AI主动发起对话的功能，包括：
1. 沉默时长检测
2. 概率触发机制
3. 临时概率提升（模拟真人"等待回应"状态）
4. 时间段控制和平滑过渡
5. 用户活跃度检测
6. 失败处理和冷却机制

作者: Him666233
版本: V1.2.4

v1.2.0 更新：
- 支持其他插件的 on_llm_request 钩子注入（如 emotionai）
- 通过创建虚拟 event 对象并手动触发钩子实现兼容
"""

import time
import asyncio
import random
import threading
import re
from datetime import datetime
from typing import Dict, Optional, Tuple, List
from pathlib import Path
import json

from astrbot import logger
from astrbot.core.star import Context
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.message.components import Plain, At, BaseMessageComponent
from astrbot.core.provider.entities import ProviderRequest
from astrbot.api.all import AstrBotMessage, MessageType, MessageMember

from .ai_error_formatter import format_ai_error
from .session_scope import raw_id, split_key
from .persona_selection import session_persona
from .reply_output import clean_text
from .proactive_session import ProactiveSession
from .group_policy import group_ids
from .identity_prompt import IdentityPromptBuilder
from .group_role_resolver import GroupRoleResolver
from .ai_fallback import call_ai_with_fallback

# 🆕 v1.2.0: 导入钩子调用相关模块
from astrbot.core.star.star_handler import EventType

# 🆕 v1.2.0: 标记键名（与 reply_handler.py 保持一致）
PLUGIN_REQUEST_MARKER = "_group_chat_plus_request"
PLUGIN_CUSTOM_CONTEXTS = "_group_chat_plus_contexts"
PLUGIN_CUSTOM_SYSTEM_PROMPT = "_group_chat_plus_system_prompt"
PLUGIN_CUSTOM_PROMPT = "_group_chat_plus_prompt"
PLUGIN_IMAGE_URLS = "_group_chat_plus_image_urls"
PLUGIN_CURRENT_MESSAGE = "_group_chat_plus_current_message"
# 🆕 v1.2.2-hotfix.1: 存储插件静态系统指令，由 on_llm_request 追加到 system_prompt 末尾
PLUGIN_CUSTOM_STATIC_INSTRUCTIONS = "_group_chat_plus_static_instructions"


class ProactiveChatManager:
    """
    主动对话管理器

    核心功能：
    1. 维护每个群聊的沉默计时器和状态
    2. 定期检查是否应该触发主动对话
    3. 处理时间段禁用和平滑过渡
    4. 管理临时概率提升机制（AI发言后等待回应）
    5. 处理连续失败和冷却
    """

    # ========== 类变量 - 全局状态管理 ==========

    # 线程锁（用于保护共享状态）
    _lock = threading.Lock()

    # 每个群聊的状态
    # 格式: {chat_key: {...}}
    _chat_states: Dict[str, dict] = {}

    # 后台检查任务
    _background_task: Optional[asyncio.Task] = None
    _is_running: bool = False

    # 状态持久化路径
    _data_dir: Optional[str] = None
    # 调试日志开关（与 main.py 同款）
    _debug_mode: bool = False
    # 模块级全局开关（由 main.py 统一赋值：utils.proactive_chat_manager.DEBUG_MODE = True/False）
    try:
        from . import DEBUG_MODE as DEBUG_MODE  # type: ignore
    except Exception:
        DEBUG_MODE = False

    # 🆕 临时概率提升状态
    # 格式: {chat_key: {"boost_value": 0.5, "boost_until": timestamp, "triggered_by_proactive": True}}
    _temp_probability_boost: Dict[str, dict] = {}

    # ========== 🔧 配置参数集中提取（避免运行时多次读取） ==========
    # 吐槽系统配置
    _enable_complaint_system: bool = True
    _complaint_trigger_threshold: int = 2
    _complaint_level_light: int = 2
    _complaint_level_medium: int = 3
    _complaint_level_strong: int = 4
    _complaint_probability_light: float = 0.3
    _complaint_probability_medium: float = 0.6
    _complaint_probability_strong: float = 0.8
    _complaint_max_accumulation: int = 15
    _complaint_decay_on_success: int = 2
    _complaint_decay_check_interval: int = 6 * 3600
    _complaint_decay_no_failure_threshold: int = 12 * 3600
    _complaint_decay_amount: int = 1
    # 自适应主动对话配置
    _enable_adaptive_proactive: bool = True
    _interaction_score_min: int = 10
    _interaction_score_max: int = 100
    _score_increase_on_success: int = 15
    _score_decrease_on_fail: int = 8
    _score_quick_reply_bonus: int = 5
    _score_multi_user_bonus: int = 10
    _score_streak_bonus: int = 5
    _score_revival_bonus: int = 20
    _interaction_score_decay_rate: int = 2
    # 主动对话基础配置
    _proactive_enabled_groups = frozenset()
    _group_policy = None
    _platform_meta = {}
    _proactive_silence_threshold: int = 600
    _proactive_cooldown_duration: int = 1800
    _proactive_max_consecutive_failures: int = 2
    _proactive_failure_threshold_perturbation: float = 0.0
    _proactive_failure_sequence_probability: float = -1.0
    _proactive_normal_reply_cooldown: int = (
        60  # 🆕 v1.2.2-hotfix.1: 普通对话后的主动对话冷静期（秒）
    )
    _proactive_require_user_activity: bool = True
    _proactive_min_user_messages: int = 3
    _proactive_probability: float = 0.3
    _proactive_user_activity_window: int = 300
    # 时间段控制配置
    _proactive_enable_quiet_time: bool = False
    _proactive_quiet_start: str = "23:00"
    _proactive_quiet_end: str = "07:00"
    _proactive_transition_minutes: int = 30
    _enable_dynamic_proactive_probability: bool = False
    _proactive_time_periods: str = "[]"
    _proactive_time_transition_minutes: int = 45
    _proactive_time_min_factor: float = 0.0
    _proactive_time_max_factor: float = 2.0
    _proactive_time_use_smooth_curve: bool = True
    _proactive_check_interval: int = 60
    _proactive_temp_boost_probability: float = 0.5
    _proactive_temp_boost_duration: int = 120
    # 主动对话提示词配置
    _proactive_prompt: str = ""
    _proactive_retry_prompt: str = ""
    # 注意力感知主动对话配置
    _enable_attention_mechanism: bool = False
    _proactive_use_attention: bool = True
    _proactive_attention_reference_probability: float = 0.7
    _proactive_attention_rank_weights: str = "1:55,2:25,3:12,4:8"
    _proactive_attention_max_selected_users: int = 2
    _proactive_focus_last_user_probability: float = 0.6
    # 上下文和消息格式配置
    _max_context_messages: int = 20
    _include_timestamp: bool = True
    _include_sender_info: bool = True
    # 记忆注入配置
    _enable_memory_injection: bool = False
    _memory_plugin_mode: str = "legacy"
    _livingmemory_top_k: int = 5
    _livingmemory_version: str = "auto"
    _livingmemory_persona_compat_mode: str = "auto"
    # 工具提醒配置
    _enable_tools_reminder: bool = False
    _tools_reminder_persona_filter: bool = False
    # 超时警告配置
    _proactive_generation_timeout_warning: int = 15
    # 📦 消息缓存配置（用于读取缓存时过滤过期消息）
    _pending_cache_max_count: int = 10  # 缓存最大条数
    _pending_cache_ttl_seconds: int = 1800  # 缓存过期时间（秒）
    # 系统保护上限（与 main.py 保持一致）
    _CACHE_MAX_COUNT_LIMIT: int = 50  # 缓存条数硬上限
    # 🔄 AI重复消息拦截配置（由 main.py 传入）
    _enable_duplicate_filter: bool = True  # 启用AI重复消息拦截
    _duplicate_filter_check_count: int = 5  # 重复检测参考消息条数
    _enable_duplicate_time_limit: bool = True  # 启用重复检测时效性判断
    _duplicate_filter_time_limit: int = 1800  # 重复检测时效(秒)
    # 🔒 重复检测硬上限常量（与 main.py 保持一致，防止内存泄漏）
    _DUPLICATE_CHECK_COUNT_LIMIT: int = 50  # 检查条数硬上限
    _DUPLICATE_CACHE_SIZE_LIMIT: int = 100  # 缓存大小硬上限
    _DUPLICATE_TIME_LIMIT_MAX: int = 7200  # 时效硬上限（2小时）
    # 🆕 主动对话@转换配置
    _enable_proactive_at_conversion: bool = False
    # 🆕 主动对话AI预判断配置
    _enable_proactive_ai_judge: bool = False
    _proactive_ai_judge_include_persona: bool = True
    _proactive_ai_judge_persona_name: str = ""
    _proactive_ai_judge_prompt: str = ""
    _proactive_ai_judge_timeout: int = 15
    _enable_proactive_ai_reasoning: bool = False
    _proactive_ai_reasoning_log: bool = False
    _proactive_ai_reasoning_log_mode: str = "processed"
    _judgment_reasoning_start_marker: str = ""
    _judgment_reasoning_end_marker: str = ""
    _decision_ai_provider_id: str = ""
    # 🆕 备用提供商（冗余/Failover）
    _decision_ai_fallback_provider_ids: List[str] = []  # 判断型AI共用（读空气#1/预判断#3/频率#5）
    _proactive_gen_fallback_provider_ids: List[str] = []  # 主动对话生成AI专用（#4）
    # 🔄 共享的AI回复缓存引用（由 main.py 传入，用于重复检测）
    # 格式: {chat_id: [{"content": "回复内容", "timestamp": 时间戳}]}
    # 注意：主动对话和普通对话共享同一个缓存，确保跨模式也能检测重复
    _shared_replies_cache: Optional[Dict[str, list]] = None
    _CACHE_TTL_LIMIT: int = 7200  # 缓存过期时间硬上限（2小时）

    # ========== 初始化和生命周期 ==========

    @classmethod
    def initialize(cls, data_dir: str):
        """
        初始化管理器

        Args:
            data_dir: 数据存储目录
        """
        cls._data_dir = data_dir
        cls._load_states_from_disk()
        if getattr(cls, "_debug_mode", False) or getattr(cls, "DEBUG_MODE", False):
            logger.info("[主动对话管理器] 已初始化")

    @classmethod
    async def start_background_task(
        cls, context: Context, config: dict, plugin_instance
    ):
        """
        启动后台检查任务

        Args:
            context: AstrBot Context对象
            config: 插件配置
            plugin_instance: 插件实例
        """
        if cls._is_running:
            logger.warning("[主动对话管理器] 后台任务已在运行")
            return

        # 同步调试开关
        try:
            cls._debug_mode = bool(getattr(plugin_instance, "debug_mode", False))
        except Exception:
            cls._debug_mode = False

        # ========== 🔧 直接使用传入的配置值 ==========
        # 说明：配置由 main.py 统一提取后传入，此处直接使用传入的值，
        # 不再提供默认值（避免 AstrBot 平台多次读取配置的问题）
        # 吐槽系统配置
        cls._enable_complaint_system = config["enable_complaint_system"]
        cls._complaint_trigger_threshold = config["complaint_trigger_threshold"]
        cls._complaint_level_light = config["complaint_level_light"]
        cls._complaint_level_medium = config["complaint_level_medium"]
        cls._complaint_level_strong = config["complaint_level_strong"]
        cls._complaint_probability_light = config["complaint_probability_light"]
        cls._complaint_probability_medium = config["complaint_probability_medium"]
        cls._complaint_probability_strong = config["complaint_probability_strong"]
        cls._complaint_max_accumulation = config["complaint_max_accumulation"]
        cls._complaint_decay_on_success = config["complaint_decay_on_success"]
        cls._complaint_decay_check_interval = config["complaint_decay_check_interval"]
        cls._complaint_decay_no_failure_threshold = config[
            "complaint_decay_no_failure_threshold"
        ]
        cls._complaint_decay_amount = config["complaint_decay_amount"]
        # 自适应主动对话配置
        cls._enable_adaptive_proactive = config["enable_adaptive_proactive"]
        cls._interaction_score_min = config["interaction_score_min"]
        cls._interaction_score_max = config["interaction_score_max"]
        cls._score_increase_on_success = config["score_increase_on_success"]
        cls._score_decrease_on_fail = config["score_decrease_on_fail"]
        cls._score_quick_reply_bonus = config["score_quick_reply_bonus"]
        cls._score_multi_user_bonus = config["score_multi_user_bonus"]
        cls._score_streak_bonus = config["score_streak_bonus"]
        cls._score_revival_bonus = config["score_revival_bonus"]
        cls._interaction_score_decay_rate = config["interaction_score_decay_rate"]
        # 主动对话基础配置
        cls._proactive_enabled_groups = group_ids(config["proactive_enabled_groups"])
        cls._group_policy = config["group_policy"]
        cls._platform_meta = config["platform_meta"]
        cls._proactive_silence_threshold = config["proactive_silence_threshold"]
        cls._proactive_cooldown_duration = config["proactive_cooldown_duration"]
        cls._proactive_max_consecutive_failures = config[
            "proactive_max_consecutive_failures"
        ]
        cls._proactive_failure_threshold_perturbation = config[
            "proactive_failure_threshold_perturbation"
        ]
        cls._proactive_failure_sequence_probability = config[
            "proactive_failure_sequence_probability"
        ]
        cls._proactive_normal_reply_cooldown = config.get(
            "proactive_normal_reply_cooldown", 60
        )  # 🆕 v1.2.2-hotfix.1: 普通对话后的主动对话冷静期
        cls._proactive_require_user_activity = config["proactive_require_user_activity"]
        cls._proactive_min_user_messages = config["proactive_min_user_messages"]
        cls._proactive_probability = config["proactive_probability"]
        cls._proactive_user_activity_window = config["proactive_user_activity_window"]
        # 时间段控制配置
        cls._proactive_enable_quiet_time = config["proactive_enable_quiet_time"]
        cls._proactive_quiet_start = config["proactive_quiet_start"]
        cls._proactive_quiet_end = config["proactive_quiet_end"]
        cls._proactive_transition_minutes = config["proactive_transition_minutes"]
        cls._enable_dynamic_proactive_probability = config[
            "enable_dynamic_proactive_probability"
        ]
        cls._proactive_time_periods = config["proactive_time_periods"]
        cls._proactive_time_transition_minutes = config[
            "proactive_time_transition_minutes"
        ]
        cls._proactive_time_min_factor = config["proactive_time_min_factor"]
        cls._proactive_time_max_factor = config["proactive_time_max_factor"]
        cls._proactive_time_use_smooth_curve = config["proactive_time_use_smooth_curve"]
        cls._proactive_check_interval = config["proactive_check_interval"]
        cls._proactive_temp_boost_probability = config[
            "proactive_temp_boost_probability"
        ]
        cls._proactive_temp_boost_duration = config["proactive_temp_boost_duration"]
        # 主动对话提示词配置
        cls._proactive_prompt = config["proactive_prompt"]
        cls._proactive_retry_prompt = config["proactive_retry_prompt"]
        # 注意力感知主动对话配置
        cls._enable_attention_mechanism = config["enable_attention_mechanism"]
        cls._proactive_use_attention = config["proactive_use_attention"]
        cls._proactive_attention_reference_probability = config[
            "proactive_attention_reference_probability"
        ]
        cls._proactive_attention_rank_weights = config[
            "proactive_attention_rank_weights"
        ]
        cls._proactive_attention_max_selected_users = config[
            "proactive_attention_max_selected_users"
        ]
        cls._proactive_focus_last_user_probability = config[
            "proactive_focus_last_user_probability"
        ]
        # 上下文和消息格式配置
        cls._max_context_messages = config["max_context_messages"]
        cls._include_timestamp = config["include_timestamp"]
        cls._include_sender_info = config["include_sender_info"]
        # 记忆注入配置
        cls._enable_memory_injection = config["enable_memory_injection"]
        cls._memory_plugin_mode = config["memory_plugin_mode"]
        cls._livingmemory_top_k = config["livingmemory_top_k"]
        cls._livingmemory_version = config.get("livingmemory_version", "auto")
        cls._livingmemory_persona_compat_mode = config.get(
            "livingmemory_persona_compat_mode", "auto"
        )
        # 工具提醒配置
        cls._enable_tools_reminder = config["enable_tools_reminder"]
        cls._tools_reminder_persona_filter = config.get(
            "tools_reminder_persona_filter", False
        )
        # 超时警告配置
        cls._proactive_generation_timeout_warning = config[
            "proactive_generation_timeout_warning"
        ]
        # 📦 消息缓存配置（用于读取缓存时过滤过期消息）
        # 直接从 main.py 传递的配置字典中获取（已在 main.py 中完成验证和硬上限保护）
        cls._pending_cache_max_count = config["pending_cache_max_count"]
        cls._pending_cache_ttl_seconds = config["pending_cache_ttl_seconds"]
        if cls._debug_mode:
            logger.info(
                f"[主动对话管理器] 📦 缓存配置: 最大条数={cls._pending_cache_max_count}, "
                f"过期时间={cls._pending_cache_ttl_seconds}秒"
            )

        # 🔄 AI重复消息拦截配置（直接使用 main.py 传入的已处理值，硬上限已在 main.py 中应用）
        cls._enable_duplicate_filter = config["enable_duplicate_filter"]
        cls._duplicate_filter_check_count = config["duplicate_filter_check_count"]
        cls._enable_duplicate_time_limit = config["enable_duplicate_time_limit"]
        cls._duplicate_filter_time_limit = config["duplicate_filter_time_limit"]
        # 🆕 主动对话@转换配置
        cls._enable_proactive_at_conversion = config["enable_proactive_at_conversion"]
        # 🆕 主动对话AI预判断配置
        cls._enable_proactive_ai_judge = config.get("enable_proactive_ai_judge", False)
        cls._proactive_ai_judge_include_persona = config.get(
            "proactive_ai_judge_include_persona", True
        )
        cls._proactive_ai_judge_persona_name = config.get(
            "proactive_ai_judge_persona_name", ""
        )
        cls._proactive_ai_judge_prompt = config.get("proactive_ai_judge_prompt", "")
        cls._proactive_ai_judge_timeout = config.get("proactive_ai_judge_timeout", 15)
        cls._enable_proactive_ai_reasoning = config.get(
            "enable_proactive_ai_reasoning", False
        )
        cls._proactive_ai_reasoning_log = config.get(
            "proactive_ai_reasoning_log", False
        )
        cls._proactive_ai_reasoning_log_mode = config.get(
            "proactive_ai_reasoning_log_mode", "processed"
        )
        cls._judgment_reasoning_start_marker = config.get(
            "judgment_reasoning_start_marker", ""
        )
        cls._judgment_reasoning_end_marker = config.get(
            "judgment_reasoning_end_marker", ""
        )
        cls._decision_ai_provider_id = config.get("decision_ai_provider_id", "")
        cls._decision_ai_fallback_provider_ids = config.get("decision_ai_fallback_provider_ids", [])
        cls._proactive_gen_fallback_provider_ids = config.get("proactive_gen_fallback_provider_ids", [])
        # 🔄 获取共享的AI回复缓存引用（与普通对话共享，用于跨模式重复检测）
        if hasattr(plugin_instance, "recent_replies_cache"):
            cls._shared_replies_cache = plugin_instance.recent_replies_cache
        else:
            cls._shared_replies_cache = {}
            logger.warning("[主动对话管理器] ⚠️ 未找到共享回复缓存，将使用独立缓存")
        if cls._debug_mode:
            logger.info(
                f"[主动对话管理器] 🔄 重复消息拦截配置: 启用={cls._enable_duplicate_filter}, "
                f"检查条数={cls._duplicate_filter_check_count}, "
                f"时效性={cls._enable_duplicate_time_limit}, "
                f"时效={cls._duplicate_filter_time_limit}秒, "
                f"共享缓存={'已连接' if cls._shared_replies_cache is not None else '独立'}"
            )

        # 🆕 v1.2.0: AI回复内容过滤配置（与普通回复流程共享相同配置）
        cls._enable_output_content_filter = config["enable_output_content_filter"]
        cls._output_content_filter_rules = config["output_content_filter_rules"]
        cls._enable_save_content_filter = config["enable_save_content_filter"]
        cls._save_content_filter_rules = config["save_content_filter_rules"]
        # 获取共享的 content_filter 实例（与普通对话共享，确保过滤逻辑一致）
        if hasattr(plugin_instance, "content_filter"):
            cls._content_filter = plugin_instance.content_filter
        else:
            # 如果没有共享实例，创建独立的过滤器（冗余设计，确保功能可用）
            from .content_filter import ContentFilterManager

            cls._content_filter = ContentFilterManager(
                enable_output_filter=cls._enable_output_content_filter,
                output_filter_rules=cls._output_content_filter_rules,
                enable_save_filter=cls._enable_save_content_filter,
                save_filter_rules=cls._save_content_filter_rules,
                debug_mode=cls._debug_mode,
            )
            logger.warning("[主动对话管理器] ⚠️ 未找到共享内容过滤器，已创建独立实例")
        if cls._debug_mode:
            logger.info(
                f"[主动对话管理器] 🧹 内容过滤配置: "
                f"输出过滤={'启用' if cls._enable_output_content_filter else '禁用'}({len(cls._output_content_filter_rules)}条规则), "
                f"保存过滤={'启用' if cls._enable_save_content_filter else '禁用'}({len(cls._save_content_filter_rules)}条规则), "
                f"过滤器={'共享' if hasattr(plugin_instance, 'content_filter') else '独立'}"
            )

        # 🧬 身份提示配置（从 main.py 实例变量传入）
        cls._enable_identity_prompt = config.get("enable_identity_prompt", False)
        cls._identity_prompt_ai_targets = config.get("identity_prompt_ai_targets", "all_four")
        cls._identity_prompt_include_group_info = config.get("identity_prompt_include_group_info", False)
        cls._identity_prompt_save_to_history = config.get("identity_prompt_save_to_history", False)
        cls._identity_prompt_save_group_mode = config.get("identity_prompt_save_group_mode", "identity_only")
        cls._enable_group_role_display = config.get("enable_group_role_display", False)

        # 🆕 配置合理性检查：吐槽系统配置（使用已提取的类变量）
        cls._validate_complaint_config_internal()

        cls._is_running = True
        cls._background_task = asyncio.create_task(
            cls._background_check_loop(context, config, plugin_instance)
        )
        if cls._debug_mode or getattr(cls, "DEBUG_MODE", False):
            logger.info("✅ [主动对话管理器] 后台检查任务已启动")

    @classmethod
    async def stop_background_task(cls):
        """停止后台检查任务"""
        cls._is_running = False
        if cls._background_task:
            cls._background_task.cancel()
            try:
                await cls._background_task
            except asyncio.CancelledError:
                pass
        cls._save_states_to_disk()
        if cls._debug_mode or getattr(cls, "DEBUG_MODE", False):
            logger.info("⏹️ [主动对话管理器] 后台检查任务已停止")

    @classmethod
    def _validate_complaint_config(cls, config):
        """
        🔧 修复：验证吐槽系统配置的合理性

        检查规则：
        1. 吐槽系统基于累积失败次数 (total_proactive_failures) 触发，不受冷却影响
        2. 连续失败次数 (consecutive_failures) 用于判断是否进入冷却，与吐槽系统分离
        3. 配置检查：吐槽等级应该 <= max_failures * 2，否则可能很难触发

        说明：
        - 旧版本中吐槽系统依赖 consecutive_failures，导致冷却后吐槽系统被重置
        - 新版本中吐槽系统使用独立的 total_proactive_failures，持续累积
        - 只有成功互动时才会重置 total_proactive_failures

        Args:
            config: 插件配置字典 或 插件实例（会自动提取config属性）
        """
        # 🆕 智能处理：如果传入的是插件实例，提取其 config 属性
        if hasattr(config, "config"):
            config = config.config

        # 🔧 使用字典键访问替代 config.get()，避免 astrBot 平台多次读取配置的问题
        # 检查是否启用了吐槽系统
        enable_complaint = (
            config["enable_complaint_system"]
            if "enable_complaint_system" in config
            else True
        )
        if not enable_complaint:
            return

        max_failures = (
            config["proactive_max_consecutive_failures"]
            if "proactive_max_consecutive_failures" in config
            else 3
        )
        complaint_trigger = (
            config["complaint_trigger_threshold"]
            if "complaint_trigger_threshold" in config
            else 2
        )
        complaint_light = (
            config["complaint_level_light"] if "complaint_level_light" in config else 2
        )
        complaint_medium = (
            config["complaint_level_medium"]
            if "complaint_level_medium" in config
            else 3
        )
        complaint_strong = (
            config["complaint_level_strong"]
            if "complaint_level_strong" in config
            else 4
        )

        warnings = []
        infos = []

        # 🔧 修复后的说明：吐槽系统基于累积失败次数，可以 >= max_failures
        infos.append(
            " 吐槽系统基于累积失败次数 (total_proactive_failures)，"
            "不受冷却影响，可以持续累积"
        )
        infos.append(
            f"  - 连续失败次数 (consecutive_failures): 用于冷却判断，达到 {max_failures} 次进入冷却"
        )
        infos.append(
            "  - 累积失败次数 (total_proactive_failures): 用于吐槽系统，只在成功互动时重置"
        )

        # 合理性建议（不是强制要求）
        max_complaint = max(complaint_light, complaint_medium, complaint_strong)
        if max_complaint > max_failures * 3:
            warnings.append(
                f"⚠️ 最高吐槽等级 ({max_complaint}) 过高（> {max_failures * 3}），"
                f"可能需要很长时间才能触发。建议设置在 {max_failures} ~ {max_failures * 2} 之间"
            )

        # 输出信息
        if infos or warnings:
            logger.info("📢 ========== 主动对话吐槽系统配置说明 ==========")
            for info in infos:
                logger.info(info)
            if warnings:
                logger.warning("\n⚠️ 配置建议")
                for idx, warning in enumerate(warnings, 1):
                    logger.warning(f"  {idx}. {warning}")
            logger.info(
                f"\n💡 当前配置："
                f"\n  - 最大连续失败次数（冷却阈值）: {max_failures}"
                f"\n  - 吐槽触发阈值: {complaint_trigger}"
                f"\n  - 轻度吐槽阈值: {complaint_light}"
                f"\n  - 明显吐槽阈值: {complaint_medium}"
                f"\n  - 强烈吐槽阈值: {complaint_strong}"
            )
            logger.info("====================================================")

    @classmethod
    def _validate_complaint_config_internal(cls):
        """
        🔧 内部验证方法：使用已提取的类变量验证吐槽系统配置的合理性

        此方法在 start_background_task 中配置提取完成后调用
        """
        # 检查是否启用了吐槽系统
        if not cls._enable_complaint_system:
            return

        max_failures = cls._proactive_max_consecutive_failures
        complaint_trigger = cls._complaint_trigger_threshold
        complaint_light = cls._complaint_level_light
        complaint_medium = cls._complaint_level_medium
        complaint_strong = cls._complaint_level_strong

        warnings = []
        infos = []

        # 🔧 修复后的说明：吐槽系统基于累积失败次数，可以 >= max_failures
        infos.append(
            " 吐槽系统基于累积失败次数 (total_proactive_failures)，"
            "不受冷却影响，可以持续累积"
        )
        infos.append(
            f"  - 连续失败次数 (consecutive_failures): 用于冷却判断，达到 {max_failures} 次进入冷却"
        )
        infos.append(
            "  - 累积失败次数 (total_proactive_failures): 用于吐槽系统，只在成功互动时重置"
        )

        # 合理性建议（不是强制要求）
        max_complaint = max(complaint_light, complaint_medium, complaint_strong)
        if max_complaint > max_failures * 3:
            warnings.append(
                f"⚠️ 最高吐槽等级 ({max_complaint}) 过高（> {max_failures * 3}），"
                f"可能需要很长时间才能触发。建议设置在 {max_failures} ~ {max_failures * 2} 之间"
            )

        # 输出信息
        if infos or warnings:
            logger.info("📢 ========== 主动对话吐槽系统配置说明 ==========")
            for info in infos:
                logger.info(info)
            if warnings:
                logger.warning("\n⚠️ 配置建议：")
                for idx, warning in enumerate(warnings, 1):
                    logger.warning(f"  {idx}. {warning}")
            logger.info(
                f"\n💡 当前配置："
                f"\n  - 最大连续失败次数（冷却阈值）: {max_failures}"
                f"\n  - 吐槽触发阈值: {complaint_trigger}"
                f"\n  - 轻度吐槽阈值: {complaint_light}"
                f"\n  - 明显吐槽阈值: {complaint_medium}"
                f"\n  - 强烈吐槽阈值: {complaint_strong}"
            )
            logger.info("====================================================")

    # ========== 工具方法 ==========

    @staticmethod
    def parse_rank_weights(weight_str: str) -> list:
        """
        解析排名权重配置字符串

        Args:
            weight_str: 权重配置字符串，格式：'1:55,2:25,3:12,4:8'

        Returns:
            权重列表，例如 [0.55, 0.25, 0.12, 0.08]
            如果解析失败，返回默认权重 [0.55, 0.25, 0.12, 0.08]

        Examples:
            >>> parse_rank_weights('1:55,2:25,3:12,4:8')
            [0.55, 0.25, 0.12, 0.08]
            >>> parse_rank_weights('1:70,2:30')
            [0.7, 0.3]
            >>> parse_rank_weights('1:0.4,2:0.3,3:0.2,4:0.1')
            [0.4, 0.3, 0.2, 0.1]
        """
        default_weights = [0.55, 0.25, 0.12, 0.08]

        try:
            if not weight_str or not isinstance(weight_str, str):
                logger.warning(
                    f"[权重解析] 配置为空或类型错误: {weight_str}，使用默认权重"
                )
                return default_weights

            # 去除空格
            weight_str = weight_str.strip()

            # 按逗号分割各个排名配置
            parts = weight_str.split(",")
            if not parts:
                logger.warning("[权重解析] 配置格式错误（无内容），使用默认权重")
                return default_weights

            # 解析每个 "排名:权重" 对
            rank_weight_dict = {}
            for part in parts:
                part = part.strip()
                if ":" not in part:
                    logger.warning(
                        f"[权重解析] 跳过格式错误的配置项: {part}（缺少冒号）"
                    )
                    continue

                try:
                    rank_str, weight_str_part = part.split(":", 1)
                    rank = int(rank_str.strip())
                    weight = float(weight_str_part.strip())

                    if rank < 1:
                        logger.warning(
                            f"[权重解析] 跳过无效排名: {rank}（排名必须>=1）"
                        )
                        continue

                    if weight < 0:
                        logger.warning(
                            f"[权重解析] 跳过负数权重: {weight}（权重必须>=0）"
                        )
                        continue

                    rank_weight_dict[rank] = weight

                except ValueError as e:
                    logger.warning(
                        f"[权重解析] 跳过无法解析的配置项: {part}，错误: {e}"
                    )
                    continue

            if not rank_weight_dict:
                logger.warning("[权重解析] 没有有效的权重配置，使用默认权重")
                return default_weights

            # 检查排名是否从1开始连续递增
            sorted_ranks = sorted(rank_weight_dict.keys())
            if sorted_ranks[0] != 1:
                logger.warning(
                    f"[权重解析] 排名必须从1开始，当前最小排名: {sorted_ranks[0]}，使用默认权重"
                )
                return default_weights

            for i, rank in enumerate(sorted_ranks, start=1):
                if rank != i:
                    logger.warning(
                        f"[权重解析] 排名必须连续递增，发现断层: {sorted_ranks}，使用默认权重"
                    )
                    return default_weights

            # 构造权重列表（按排名顺序）
            weights = [rank_weight_dict[rank] for rank in sorted_ranks]

            # 归一化权重（使总和为1）
            total_weight = sum(weights)
            if total_weight <= 0:
                logger.warning(
                    f"[权重解析] 权重总和必须>0，当前: {total_weight}，使用默认权重"
                )
                return default_weights

            normalized_weights = [w / total_weight for w in weights]

            logger.info(
                f"[权重解析] 成功解析 {len(normalized_weights)} 个排名权重: "
                f"{', '.join([f'第{i + 1}名={w:.2%}' for i, w in enumerate(normalized_weights)])}"
            )

            return normalized_weights

        except Exception as e:
            logger.warning(f"[权重解析] 解析失败: {e}，使用默认权重", exc_info=True)
            return default_weights

    @classmethod
    def filter_expired_cached_messages(cls, cached_messages_raw: list) -> list:
        """
        📦 过滤过期的缓存消息

        在读取缓存消息时调用，确保只返回未过期且在数量限制内的消息。
        这解决了主动对话触发时，缓存中可能存在已过期但未被清理的消息的问题。

        Args:
            cached_messages_raw: 原始缓存消息列表

        Returns:
            过滤后的缓存消息列表（已移除过期消息，并限制数量）
        """
        if not cached_messages_raw:
            return []

        current_time = time.time()

        # 直接使用类变量（已在 start_background_task 中从 main.py 同步）
        # 类变量已经过 main.py 的硬上限保护，这里再加一层保护以防万一
        cache_ttl = min(
            max(60, int(cls._pending_cache_ttl_seconds)), cls._CACHE_TTL_LIMIT
        )
        cache_max_count = min(
            max(1, int(cls._pending_cache_max_count)), cls._CACHE_MAX_COUNT_LIMIT
        )

        # 过滤过期消息
        filtered_messages = []
        expired_count = 0
        for msg in cached_messages_raw:
            if isinstance(msg, dict):
                # 获取消息时间戳（兼容不同的字段名）
                msg_timestamp = msg.get("message_timestamp") or msg.get("timestamp", 0)
                if current_time - msg_timestamp < cache_ttl:
                    filtered_messages.append(msg)
                else:
                    expired_count += 1
            else:
                # 非字典类型的消息直接保留（兼容 AstrBotMessage 对象）
                filtered_messages.append(msg)

        # 🔧 修复：在限制数量前先按 message_timestamp 排序，确保保留最新的消息
        # 避免并发写入导致的顺序问题
        if len(filtered_messages) > 1:
            filtered_messages.sort(
                key=lambda m: (
                    (m.get("message_timestamp") or m.get("timestamp", 0))
                    if isinstance(m, dict)
                    else (getattr(m, "timestamp", 0) or 0)
                )
            )

        # 限制数量（保留最新的消息）
        if len(filtered_messages) > cache_max_count:
            removed_count = len(filtered_messages) - cache_max_count
            filtered_messages = filtered_messages[-cache_max_count:]
            if cls._debug_mode:
                logger.info(
                    f"[主动对话-缓存过滤] 数量超限，移除最旧的 {removed_count} 条消息"
                )

        # 输出过滤日志
        if expired_count > 0 and cls._debug_mode:
            logger.info(
                f"[主动对话-缓存过滤] 已过滤 {expired_count} 条过期消息（超过{cache_ttl}秒）"
            )

        return filtered_messages

    @classmethod
    def check_duplicate_message(cls, chat_key: str, content: str) -> bool:
        """
        🔄 检查主动对话内容是否与最近发送的消息重复

        使用与普通对话共享的缓存，确保跨模式也能检测重复。

        Args:
            chat_key: 群聊唯一标识（格式: platform:type:chat_id）
            content: 要检查的消息内容

        Returns:
            True 表示是重复消息，应该拦截；False 表示不是重复消息
        """
        # 检查是否启用重复消息拦截
        if not cls._enable_duplicate_filter:
            return False

        if not content or not content.strip():
            return False

        # 检查共享缓存是否可用
        if cls._shared_replies_cache is None:
            if cls._debug_mode:
                logger.warning("[主动对话-重复检测] 共享缓存不可用，跳过重复检测")
            return False

        content_clean = content.strip()
        current_time = time.time()

        # 从 chat_key 中提取 chat_id（格式: platform:type:chat_id）
        # 共享缓存使用 chat_id 作为 key，与普通对话保持一致
        try:
            chat_id = chat_key.split(":")[-1] if ":" in chat_key else chat_key
        except Exception:
            chat_id = chat_key

        # 获取该会话的回复缓存
        if chat_id not in cls._shared_replies_cache:
            cls._shared_replies_cache[chat_id] = []

        # 根据配置决定是否启用时效性过滤
        if cls._enable_duplicate_time_limit:
            time_limit = max(60, cls._duplicate_filter_time_limit)
            # 清理过期的回复记录
            cls._shared_replies_cache[chat_id] = [
                reply
                for reply in cls._shared_replies_cache[chat_id]
                if current_time - reply.get("timestamp", 0) < time_limit
            ]

        # 检查是否与最近N条回复重复
        check_count = max(1, cls._duplicate_filter_check_count)
        for recent_reply in cls._shared_replies_cache[chat_id][-check_count:]:
            recent_content = recent_reply.get("content", "")
            recent_timestamp = recent_reply.get("timestamp", 0)

            # 如果启用时效性判断，检查消息是否在时效内
            if cls._enable_duplicate_time_limit:
                time_limit = max(60, cls._duplicate_filter_time_limit)
                if current_time - recent_timestamp >= time_limit:
                    continue  # 超过时效，跳过此条

            if recent_content and content_clean == recent_content.strip():
                if cls._debug_mode:
                    logger.warning(
                        f"[主动对话-重复检测] 已拦截与最近回复相同的消息（{len(content_clean)} 字符）"
                    )
                return True

        return False

    @classmethod
    def convert_at_tags_to_components(
        cls,
        content: str,
        platform_id: str,
        debug_mode: bool = False,
        platform_name: str = "",
    ) -> Tuple[bool, MessageChain]:
        """
        🆕 v1.2.0: 将 AI 生成内容中的 [at:QQ号] 标签转换为真实的 At 组件

        仅在 aiocqhttp 平台下生效，其他平台直接返回原始文本消息链。

        Args:
            content: AI 生成的消息内容
            platform_id: 平台ID（适配器实例ID）
            debug_mode: 是否开启调试模式
            platform_name: 平台类型名称（如 "aiocqhttp"），用于辅助平台检测

        Returns:
            Tuple[bool, MessageChain]: (是否成功转换, 消息链)
            - 如果转换成功，返回 (True, 包含At组件的消息链)
            - 如果转换失败或不需要转换，返回 (False, 纯文本消息链)
        """
        # 匹配合法的 [at:数字] 标签（大小写不敏感，因为AI可能生成 [At:ID] 格式）
        valid_at_pattern = re.compile(r"\[at:(\d+)\]", re.IGNORECASE)

        # 检查是否包含有效的 @ 标签
        if not valid_at_pattern.search(content):
            if debug_mode:
                logger.info(
                    "[主动对话-@转换] 消息中不包含有效的 [at:QQ号] 标签，跳过转换"
                )
            return False, MessageChain().message(content)

        # 检查平台是否为 aiocqhttp
        # 同时检查 platform_id（实例ID）和 platform_name（平台类型名），兼容自定义实例ID
        is_aiocqhttp = (
            "aiocqhttp" in platform_id.lower()
            or "cqhttp" in platform_id.lower()
            or "aiocqhttp" in platform_name.lower()
            or "cqhttp" in platform_name.lower()
        )

        if not is_aiocqhttp:
            if debug_mode:
                logger.info(
                    f"[主动对话-@转换] 当前平台 ({platform_id}) 不是 aiocqhttp，跳过 @ 转换"
                )
            return False, MessageChain().message(content)

        try:
            # 构建包含 At 组件的消息链
            chain: List[BaseMessageComponent] = []
            last_idx = 0

            for match in valid_at_pattern.finditer(content):
                start, end = match.span()

                # 处理标签前的文本
                if start > last_idx:
                    text_before = content[last_idx:start]
                    if text_before:
                        chain.append(Plain(text_before))

                # 获取 QQ 号并创建 At 组件
                target_id = match.group(1)
                chain.append(At(qq=target_id))
                # 在 @ 后添加一个空格，避免与后续内容粘连
                chain.append(Plain(" "))

                last_idx = end

            # 处理最后一个标签后的剩余文本
            if last_idx < len(content):
                remaining_text = content[last_idx:]
                if remaining_text:
                    chain.append(Plain(remaining_text))

            # 如果成功构建了消息链
            if chain:
                message_chain = MessageChain(chain)
                if debug_mode:
                    at_count = len(valid_at_pattern.findall(content))
                    logger.info(
                        f"[主动对话-@转换] ✅ 成功转换 {at_count} 个 @ 标签为真实 At 组件"
                    )
                return True, message_chain
            else:
                # 如果消息链为空，返回原始内容
                return False, MessageChain().message(content)

        except Exception as e:
            # 转换失败时，记录错误并返回原始文本消息链
            logger.warning(f"[主动对话-@转换] ⚠️ 转换失败，将发送原始文本消息: {e}")
            return False, MessageChain().message(content)

    @classmethod
    def record_proactive_reply(cls, chat_key: str, content: str):
        """
        🔄 记录主动对话发送的消息到共享缓存（用于后续重复检测）

        使用与普通对话共享的缓存，确保跨模式也能检测重复。

        Args:
            chat_key: 群聊唯一标识（格式: platform:type:chat_id）
            content: 发送的消息内容
        """
        if not content or not content.strip():
            return

        # 检查共享缓存是否可用
        if cls._shared_replies_cache is None:
            if cls._debug_mode:
                logger.warning("[主动对话-重复检测] 共享缓存不可用，跳过记录")
            return

        # 从 chat_key 中提取 chat_id（格式: platform:type:chat_id）
        # 共享缓存使用 chat_id 作为 key，与普通对话保持一致
        try:
            chat_id = chat_key.split(":")[-1] if ":" in chat_key else chat_key
        except Exception:
            chat_id = chat_key

        if chat_id not in cls._shared_replies_cache:
            cls._shared_replies_cache[chat_id] = []

        # 添加到共享缓存
        cls._shared_replies_cache[chat_id].append(
            {"content": content.strip(), "timestamp": time.time()}
        )

        # 🔒 限制缓存大小（保留配置条数的2倍，最少10条，但不超过硬上限）
        max_cache_size = min(
            max(10, cls._duplicate_filter_check_count * 2),
            cls._DUPLICATE_CACHE_SIZE_LIMIT,
        )
        if len(cls._shared_replies_cache[chat_id]) > max_cache_size:
            # 丢弃最旧的消息，保留最新的
            cls._shared_replies_cache[chat_id] = cls._shared_replies_cache[chat_id][
                -max_cache_size:
            ]

        if cls._debug_mode:
            logger.info(
                f"[主动对话-重复检测] 已记录回复到共享缓存，当前缓存数: {len(cls._shared_replies_cache[chat_id])}"
            )

    # ========== 状态管理 ==========

    @classmethod
    def _get_default_state(cls) -> dict:
        """
        获取默认状态字典（包含所有字段）

        Returns:
            包含所有字段的默认状态字典
        """
        return {
            # 原有字段
            "last_bot_reply_time": 0,  # 上次AI回复时间
            "last_user_message_time": 0,  # 上次用户发言时间
            "consecutive_failures": 0,  # 连续主动对话失败次数（用于判断是否进入冷却）
            "total_proactive_failures": 0,  # 🆕 累积的主动对话失败次数（用于吐槽系统，不会在冷却时重置）
            "is_in_cooldown": False,  # 是否在冷却期
            "cooldown_until": 0,  # 冷却结束时间
            "user_message_count": 0,  # 距离上次AI回复后的用户消息数
            "last_proactive_time": 0,  # 上次主动对话时间
            "user_message_timestamps": [],  # 用户消息时间戳列表（用于活跃度检测）
            "silent_failures": 0,  # 连续沉默失败次数
            "proactive_attempts_count": 0,  # 主动对话连续尝试计数
            "last_proactive_content": None,  # 🆕 上一次主动对话的内容（用于重试时提醒AI）
            # 🆕 v1.2.0 防误判核心字段
            "proactive_active": False,  # 主动对话是否处于活跃待判定状态（只有成功发送后才为True）
            "proactive_outcome_recorded": False,  # 当前主动对话是否已记录结果（防止重复判定）
            # 🆕 v1.2.0 互动评分系统字段
            "interaction_score": 50,  # 互动评分(0-100)，初始50分
            "successful_interactions": 0,  # 成功互动总次数
            "failed_interactions": 0,  # 失败互动总次数
            "last_success_time": 0,  # 上次成功互动时间
            "consecutive_successes": 0,  # 连续成功次数
            "last_score_decay_time": time.time(),  # 上次评分衰减时间
            "quick_reply_count": 0,  # 快速回复次数(30秒内)
            "multi_user_reply_count": 0,  # 多人回复次数
            # 🆕 注意力用户追踪字段
            "last_attention_user_id": None,  # 上一次主动对话时的最高注意力用户ID
            "last_attention_user_name": None,  # 上一次主动对话时的最高注意力用户名称
            # 🆕 累积失败次数相关字段
            "last_proactive_success_time": 0,  # 上次主动对话成功时间（用于时间衰减）
            "last_complaint_decay_time": time.time(),  # 上次吐槽衰减检查时间
            # 🆕 扰动因子相关字段（在开始新一轮连续尝试时计算一次）
            "current_effective_max_failures": -1,  # 当前轮次的有效最大失败阈值（-1表示未设置，使用配置值）
            # 🆕 v1.2.2-hotfix.1: 普通对话时间追踪
            "last_normal_reply_time": 0,  # 上次普通对话（非主动）回复时间（用于冷静期和吐槽感知）
        }

    @classmethod
    def get_chat_state(cls, chat_key: str) -> dict:
        """
        获取群聊状态（确保包含所有字段，兼容旧数据）

        Args:
            chat_key: 群聊唯一标识

        Returns:
            群聊状态字典
        """
        if chat_key not in cls._chat_states:
            cls._chat_states[chat_key] = cls._get_default_state()
        else:
            # 兼容性处理：为旧数据补充缺失字段
            state = cls._chat_states[chat_key]
            default_state = cls._get_default_state()
            for key, value in default_state.items():
                if key not in state:
                    state[key] = value
        return cls._chat_states[chat_key]

    @classmethod
    def _initialize_chat_state(cls, chat_key: str):
        """
        初始化群聊状态（内部方法，在锁保护下调用）

        Args:
            chat_key: 群聊唯一标识
        """
        if chat_key not in cls._chat_states:
            cls._chat_states[chat_key] = cls._get_default_state()

    @classmethod
    def record_user_message(cls, chat_key: str):
        """
        记录用户消息（用于沉默计时器和活跃度检测）

        Args:
            chat_key: 群聊唯一标识 (格式: "aiocqhttp:group:879646332")
        """
        with cls._lock:
            if chat_key not in cls._chat_states:
                cls._initialize_chat_state(chat_key)
            current_time = time.time()
            state = cls._chat_states[chat_key]
            state["last_user_message_time"] = current_time
            state["silent_failures"] = 0  # 重置连续失败计数
            # 更新用户消息计数和时间戳（用于活跃度检测）
            state["user_message_count"] += 1
            state["user_message_timestamps"].append(current_time)
            # 清理过期的时间戳（保留最近24小时内的）
            activity_window = 24 * 3600  # 24小时
            state["user_message_timestamps"] = [
                ts
                for ts in state["user_message_timestamps"]
                if current_time - ts <= activity_window
            ]
            # 同步消息计数与时间戳数量，避免数据不一致
            state["user_message_count"] = len(state["user_message_timestamps"])

    @classmethod
    def record_bot_reply(cls, chat_key: str, is_proactive: bool = True):
        """
        记录AI回复

        Args:
            chat_key: 群聊唯一标识 (格式: "aiocqhttp:group:879646332")
            is_proactive: 是否为主动对话
        """
        with cls._lock:
            if chat_key not in cls._chat_states:
                cls._initialize_chat_state(chat_key)
            current_time = time.time()
            state = cls._chat_states[chat_key]
            state["last_bot_reply_time"] = current_time
            if is_proactive:
                state["last_proactive_time"] = current_time
                # 🆕 v1.2.0: 激活主动对话检测（表示主动对话已成功发送，等待判定）
                state["proactive_active"] = True
                # 🆕 v1.2.0: 重置结果记录标记（表示这次主动对话还未判定结果）
                state["proactive_outcome_recorded"] = False
                # 记录一次主动对话尝试
                try:
                    state["proactive_attempts_count"] = (
                        int(state.get("proactive_attempts_count", 0)) + 1
                    )
                except Exception:
                    state["proactive_attempts_count"] = 1

                if cls._debug_mode:
                    logger.info(f"🎯 [主动对话激活] 群{chat_key} - 已发送，等待判定")
            else:
                # v1.2.0: 普通回复时，如果有活跃的主动对话，需要关闭它（双重保险）
                # 这防止了在其他流程中遗漏关闭主动对话状态的情况
                if state.get("proactive_active", False):
                    if cls._debug_mode:
                        logger.info(
                            f"🔒 [主动对话关闭] 群{chat_key} - 普通回复时关闭活跃的主动对话"
                        )
                    state["proactive_active"] = False
                    # 注意：不设置 outcome_recorded，因为这不是一个判定，只是关闭
                # 🆕 v1.2.2-hotfix.1: 记录普通对话回复时间（用于冷静期和吐槽感知）
                state["last_normal_reply_time"] = current_time
                if cls._debug_mode:
                    logger.info(
                        f"[普通回复记录] 群{chat_key} - 已记录普通对话回复时间，用于主动对话冷静期"
                    )

            state["silent_failures"] = 0  # 重置连续失败计数
            # 重置用户消息计数（这是"距离上次AI回复后的用户消息数"）
            state["user_message_count"] = 0
            # 清空用户消息时间戳列表（确保活跃度检测正确）
            # 注意：这里不清空所有时间戳，只清空"距离上次AI回复后"的时间戳
            # 但为了确保活跃度检测正确，我们需要清空所有时间戳
            # 因为活跃度检测应该基于"距离上次AI回复后"的用户消息
            state["user_message_timestamps"] = []

    @classmethod
    def record_proactive_failure(
        cls,
        chat_key: str,
        max_failures: int,
        cooldown_duration: int,
        config: dict = None,
    ):
        """
        记录主动对话失败（仅在未记录过时执行）

        Args:
            chat_key: 群聊唯一标识
            max_failures: 最大连续失败次数
            cooldown_duration: 冷却持续时间(秒)
            config: 插件配置（可选，用于评分系统）
        """
        state = cls.get_chat_state(chat_key)

        # 🆕 v1.2.0: 防止重复记录失败
        if state.get("proactive_outcome_recorded", False):
            if cls._debug_mode:
                logger.info(
                    f"[主动对话失败] 群{chat_key} - 本次主动对话已记录过结果，跳过"
                )
            return

        # 🆕 v1.2.0: 关闭主动对话检测（已判定不通过）
        state["proactive_active"] = False
        # 标记为已记录
        state["proactive_outcome_recorded"] = True

        # 🔧 修复：同时累积两个失败计数器（加入概率门控）

        failure_prob = cls._proactive_failure_sequence_probability

        increment_consecutive = True
        if failure_prob == 0:
            # 0 = 永远不进入连续失败尝试（仅累积总失败次数，用于吐槽系统）
            increment_consecutive = False
        elif failure_prob == -1:
            # -1 = 不进行概率检测，行为与旧版本一致
            increment_consecutive = True
        elif 0 < failure_prob <= 1:
            roll = random.random()
            increment_consecutive = roll < failure_prob
            if cls._debug_mode:
                logger.info(
                    f"[主动对话失败-概率] 群{chat_key} - 配置={failure_prob:.2f}, 掷骰={roll:.2f}, "
                    f"计入连续失败={'是' if increment_consecutive else '否'}"
                )
        else:
            # 异常取值时退回旧逻辑
            increment_consecutive = True

        # 🆕 累积失败次数（带上限保护）

        max_complaint_accumulation = cls._complaint_max_accumulation
        old_total = state.get("total_proactive_failures", 0)
        state["total_proactive_failures"] = min(
            old_total + 1, max_complaint_accumulation
        )

        # 🆕 v1.2.0 更新互动评分
        cls.record_proactive_failure_for_score_internal(chat_key)

        # 重置用户消息计数和时间戳列表
        state["user_message_count"] = 0
        state["user_message_timestamps"] = []

        if not increment_consecutive:
            # 本次失败不参与连续失败计数，直接返回（仅影响吐槽系统等累积逻辑）
            if cls._debug_mode:
                logger.info(
                    f"[主动对话失败-计数] 群{chat_key} - 仅累积失败次数，"
                    f"连续失败未增加，当前连续失败={state.get('consecutive_failures', 0)}, "
                    f"累积失败={old_total}→{state['total_proactive_failures']}"
                )
            return

        # 计入连续失败计数并进行冷却判断
        state["consecutive_failures"] += 1  # 用于冷却判断

        if cls._debug_mode:
            logger.info(
                f"[主动对话失败-计数] 群{chat_key} - "
                f"连续失败={state['consecutive_failures']} / 阈值={max_failures}, "
                f"累积失败={old_total}→{state['total_proactive_failures']}, "
                f"冷却时长={cooldown_duration}秒"
            )

        if state["consecutive_failures"] >= max_failures:
            # 达到最大失败次数，进入冷却
            failure_count = state[
                "consecutive_failures"
            ]  # 保存失败次数，避免被重置后无法正确记录
            cls.enter_cooldown(chat_key, cooldown_duration)
            # 🔧 修复：日志中显示本轮有效阈值
            effective_threshold = state.get(
                "current_effective_max_failures", max_failures
            )
            logger.info(
                f"⚠️ [主动对话失败] 群{chat_key} - "
                f"连续失败{failure_count}次(本轮阈值={effective_threshold})，进入冷却期{cooldown_duration}秒"
            )

    @classmethod
    def enter_cooldown(cls, chat_key: str, duration: int):
        """
        进入冷却期

        Args:
            chat_key: 群聊唯一标识
            duration: 冷却持续时间(秒)
        """
        state = cls.get_chat_state(chat_key)
        state["is_in_cooldown"] = True
        state["cooldown_until"] = time.time() + duration
        state["consecutive_failures"] = 0  # 🔧 重置连续失败次数（用于下一轮冷却判断）
        state[
            "current_effective_max_failures"
        ] = -1  # 🔧 重置扰动阈值（下一轮重新计算）
        # 🔧 注意：不重置 total_proactive_failures，它会持续累积用于吐槽系统
        # 只有成功互动时才会重置 total_proactive_failures
        # 进入冷却时，取消临时概率提升并重置连续尝试
        try:
            cls.deactivate_temp_probability_boost(chat_key, "进入冷却期")
        except Exception:
            pass
        state["proactive_attempts_count"] = 0
        state["last_proactive_content"] = None  # 🆕 清空上一次主动对话内容

    @classmethod
    def is_in_cooldown(cls, chat_key: str) -> bool:
        """
        检查是否在冷却期

        Args:
            chat_key: 群聊唯一标识

        Returns:
            是否在冷却期
        """
        state = cls.get_chat_state(chat_key)

        if not state["is_in_cooldown"]:
            return False

        # 检查冷却是否已结束
        if time.time() >= state["cooldown_until"]:
            state["is_in_cooldown"] = False
            state["cooldown_until"] = 0
            logger.info(f"✅ [冷却结束] 群{chat_key} - 可以再次尝试主动对话")
            return False

        return True

    # ========== 🆕 临时概率提升机制 ==========

    @classmethod
    def activate_temp_probability_boost(
        cls, chat_key: str, boost_value: float, duration: int
    ):
        """
        激活临时概率提升（AI主动发言后）

        模拟真人发完消息后会留意群里的反应

        Args:
            chat_key: 群聊唯一标识
            boost_value: 提升的概率值
            duration: 持续时间(秒)
        """
        cls._temp_probability_boost[chat_key] = {
            "boost_value": boost_value,
            "boost_until": time.time() + duration,
            "triggered_by_proactive": True,
        }
        logger.info(
            f"✨ [临时概率提升] 群{chat_key} - "
            f"激活临时提升(+{boost_value:.2f})，持续{duration}秒"
        )

    @classmethod
    def deactivate_temp_probability_boost(cls, chat_key: str, reason: str = "回复检测"):
        """
        取消临时概率提升

        Args:
            chat_key: 群聊唯一标识
            reason: 取消原因
        """
        if chat_key in cls._temp_probability_boost:
            del cls._temp_probability_boost[chat_key]
            logger.info(f"🔻 [临时概率提升] 群{chat_key} - 已取消（原因: {reason}）")

    @classmethod
    def get_temp_probability_boost(cls, chat_key: str) -> float:
        """
        获取当前的临时概率提升值

        Args:
            chat_key: 群聊唯一标识

        Returns:
            提升的概率值，如果没有提升则返回0
        """
        if chat_key not in cls._temp_probability_boost:
            return 0.0

        boost_info = cls._temp_probability_boost[chat_key]
        current_time = time.time()

        # 检查是否已过期
        if current_time >= boost_info["boost_until"]:
            cls.deactivate_temp_probability_boost(chat_key, "超时自动取消")
            return 0.0

        return boost_info["boost_value"]

    @classmethod
    def check_and_handle_reply_after_proactive(
        cls, chat_key: str, config: dict, force: bool = False
    ):
        """
        处理“AI决定回复用户消息”这一时机下的临时概率提升清理

        新逻辑：只有当外部在“概率筛选通过 + 决策AI判断应回复”之后显式调用时才取消临时提升。
        早期的“任意用户消息到来就取消”逻辑已废弃。

        Args:
            chat_key: 群聊唯一标识
            config: 插件配置（用于获取衰减配置）
            force: 是否强制执行取消（默认False；为True时无条件取消临时提升并重置计数）
        """
        if not force:
            return

        # 无条件取消并复位相关状态（由上层在正确时机调用）
        if chat_key in cls._temp_probability_boost:
            cls.deactivate_temp_probability_boost(chat_key, "AI决定回复，取消临时提升")

        state = cls.get_chat_state(chat_key)

        # 🆕 v1.2.0: 只有当确实有主动对话活跃或连续尝试状态时才处理
        # 检查关键状态：活跃标记 或 连续尝试计数
        has_active_proactive = state.get("proactive_active", False)
        has_attempts = state.get("proactive_attempts_count", 0) > 0

        if not has_active_proactive and not has_attempts:
            # 没有活跃的主动对话，也没有连续尝试，说明是纯普通对话模式
            # 不做任何处理，直接返回
            if cls._debug_mode:
                logger.info(f"[主动对话] 群{chat_key} - 普通对话模式，跳过主动对话处理")
            return

        # 有主动对话相关状态，需要处理
        if has_active_proactive and not state.get("proactive_outcome_recorded", False):
            # 场景1: 有活跃的主动对话等待判定 → 判定为间接成功
            state["proactive_active"] = False
            state["proactive_outcome_recorded"] = True
            state["consecutive_failures"] = 0

            # 🆕 渐进式衰减：间接成功时也减少累积失败次数

            old_total_failures = state.get("total_proactive_failures", 0)
            decay_amount = cls._complaint_decay_on_success
            state["total_proactive_failures"] = max(
                0, old_total_failures - decay_amount
            )

            # 调试模式：总是输出衰减信息
            if cls._debug_mode and old_total_failures > 0:
                logger.info(
                    f"📉 [累积失败衰减-间接] 群{chat_key} - "
                    f"间接成功，累积失败次数: {old_total_failures} → {state['total_proactive_failures']} (衰减-{decay_amount})"
                )
            # 非调试模式：只在累积失败较多时输出（>=5次）
            elif not cls._debug_mode and old_total_failures >= 5:
                logger.info(
                    f"📉 [累积失败衰减-间接] 群{chat_key} - "
                    f"间接成功，累积失败: {old_total_failures} → {state['total_proactive_failures']}"
                )

            state["consecutive_successes"] = state.get("consecutive_successes", 0) + 1
            state["proactive_attempts_count"] = 0
            state["last_proactive_content"] = None  # 🆕 清空上一次主动对话内容
            state["last_proactive_success_time"] = time.time()
            logger.info(
                f"✅ [主动对话成功-间接] 群{chat_key} - 主动对话激活互动，AI决定回复"
            )
        elif has_attempts:
            # 场景2: 有连续尝试计数（说明之前有主动对话失败），AI决定回复，重置连续尝试
            state["consecutive_failures"] = 0

            # 🆕 渐进式衰减：AI决定回复时也减少累积失败次数

            old_total_failures = state.get("total_proactive_failures", 0)
            decay_amount = cls._complaint_decay_on_success
            state["total_proactive_failures"] = max(
                0, old_total_failures - decay_amount
            )

            # 调试模式：总是输出衰减信息
            if cls._debug_mode and old_total_failures > 0:
                logger.info(
                    f"📉 [累积失败衰减-决定回复] 群{chat_key} - "
                    f"AI决定回复，累积失败次数: {old_total_failures} → {state['total_proactive_failures']} (衰减-{decay_amount})"
                )
            # 非调试模式：只在累积失败较多时输出（>=5次）
            elif not cls._debug_mode and old_total_failures >= 5:
                logger.info(
                    f"📉 [累积失败衰减-决定回复] 群{chat_key} - "
                    f"AI决定回复，累积失败: {old_total_failures} → {state['total_proactive_failures']}"
                )

            state["proactive_attempts_count"] = 0
            state["last_proactive_content"] = None  # 🆕 清空上一次主动对话内容
            state["last_proactive_success_time"] = time.time()
            if cls._debug_mode:
                logger.info(f"[主动对话] 群{chat_key} - AI决定回复，重置连续尝试计数")

    # ========== 🆕 v1.2.0 互动评分系统 ==========

    @classmethod
    def update_interaction_score(
        cls, chat_key: str, delta: int, reason: str, config: dict = None
    ):
        """
        更新互动评分

        Args:
            chat_key: 群聊唯一标识
            delta: 评分变化量（正数加分，负数扣分）
            reason: 变化原因
            config: 插件配置（已废弃，保留参数兼容性，实际使用类变量）
        """

        if not cls._enable_adaptive_proactive:
            return

        state = cls.get_chat_state(chat_key)
        old_score = state.get("interaction_score", 50)

        # 计算新评分（限制在10-100范围内）

        min_score = cls._interaction_score_min
        max_score = cls._interaction_score_max
        new_score = max(min_score, min(max_score, old_score + delta))

        state["interaction_score"] = new_score

        # 记录评分变化
        # 调试模式：输出所有变化
        if cls._debug_mode:
            logger.info(
                f"📊 [互动评分] 群{chat_key} - {reason}: {old_score}分 → {new_score}分 (变化{delta:+d})"
            )
        # 非调试模式：只输出关键变化
        else:
            # 1. 跨越重要阈值（30分、50分、70分）
            thresholds = [30, 50, 70]
            crossed_threshold = False
            for threshold in thresholds:
                if (old_score < threshold <= new_score) or (
                    old_score > threshold >= new_score
                ):
                    crossed_threshold = True
                    break

            # 2. 极端分数（<=20 或 >=90）
            is_extreme = new_score <= 20 or new_score >= 90

            # 3. 大幅变化（±15分以上）
            is_large_change = abs(delta) >= 15

            # 满足任一条件就输出
            if crossed_threshold or is_extreme or is_large_change:
                logger.info(
                    f"📊 [互动评分] 群{chat_key} - {reason}: {old_score}分 → {new_score}分 (变化{delta:+d})"
                )

        # 重要变化立即保存
        if abs(delta) >= 10:
            cls._save_states_to_disk()

    @classmethod
    def record_proactive_success(
        cls,
        chat_key: str,
        config: dict,
        is_quick: bool = False,
        is_multi_user: bool = False,
    ):
        """
        记录主动对话成功（有人回复）（仅在未记录过时执行）

        Args:
            chat_key: 群聊唯一标识
            config: 插件配置
            is_quick: 是否为快速回复（30秒内）
            is_multi_user: 是否为多人回复
        """

        if not cls._enable_adaptive_proactive:
            return

        state = cls.get_chat_state(chat_key)

        # 🆕 v1.2.0: 防止重复记录成功
        if state.get("proactive_outcome_recorded", False):
            if cls._debug_mode:
                logger.info(
                    f"[主动对话成功] 群{chat_key} - 本次主动对话已记录过结果，跳过"
                )
            return

        # 🆕 v1.2.0: 关闭主动对话检测（已判定成功）
        state["proactive_active"] = False
        # 标记为已记录
        state["proactive_outcome_recorded"] = True

        current_time = time.time()

        # 🔧 修复：重置失败相关计数（成功后处理）
        state["consecutive_failures"] = 0  # 重置连续失败次数
        state[
            "current_effective_max_failures"
        ] = -1  # 🔧 重置扰动阈值（下一轮重新计算）

        # 🆕 渐进式衰减：成功时减少累积失败次数，而不是完全清零
        # 这样更拟人化：偶尔的失败不会因为历史累积而触发过度的吐槽

        old_total_failures = state.get("total_proactive_failures", 0)
        decay_amount = cls._complaint_decay_on_success
        state["total_proactive_failures"] = max(0, old_total_failures - decay_amount)

        # 🔧 修复：重置连续尝试计数和内容，防止 check_and_handle_reply_after_proactive
        # 中的 has_attempts 分支再次执行衰减（双倍衰减 bug）
        state["proactive_attempts_count"] = 0
        state["last_proactive_content"] = None

        # 调试模式：总是输出衰减信息
        if cls._debug_mode and old_total_failures > 0:
            logger.info(
                f"📉 [累积失败衰减] 群{chat_key} - "
                f"成功互动，累积失败次数: {old_total_failures} → {state['total_proactive_failures']} (衰减-{decay_amount})"
            )
        # 非调试模式：只在累积失败较多时输出（>=5次）
        elif not cls._debug_mode and old_total_failures >= 5:
            logger.info(
                f"📉 [累积失败衰减] 群{chat_key} - "
                f"成功互动，累积失败: {old_total_failures} → {state['total_proactive_failures']}"
            )

        state["consecutive_successes"] = state.get("consecutive_successes", 0) + 1
        state["last_proactive_success_time"] = current_time  # 记录上次成功时间

        # 更新成功统计
        state["successful_interactions"] = state.get("successful_interactions", 0) + 1
        state["last_success_time"] = current_time

        # 基础加分

        base_increase = cls._score_increase_on_success
        total_increase = base_increase

        reason_parts = ["有人回复"]

        # 快速回复额外加分
        if is_quick:
            quick_bonus = cls._score_quick_reply_bonus
            total_increase += quick_bonus
            state["quick_reply_count"] = state.get("quick_reply_count", 0) + 1
            reason_parts.append("快速回复+{0}".format(quick_bonus))

        # 多人回复额外加分
        if is_multi_user:
            multi_bonus = cls._score_multi_user_bonus
            total_increase += multi_bonus
            state["multi_user_reply_count"] = state.get("multi_user_reply_count", 0) + 1
            reason_parts.append("多人接话+{0}".format(multi_bonus))

        # 连续成功加速奖励
        if state["consecutive_successes"] >= 3:
            streak_bonus = cls._score_streak_bonus
            total_increase += streak_bonus
            reason_parts.append("连续成功+{0}".format(streak_bonus))

        # 从低分复苏奖励
        current_score = state.get("interaction_score", 50)
        if current_score < 30:
            revival_bonus = cls._score_revival_bonus
            total_increase += revival_bonus
            reason_parts.append("低分复苏+{0}".format(revival_bonus))

        reason = "，".join(reason_parts)
        cls.update_interaction_score(chat_key, total_increase, reason)

    @classmethod
    def record_proactive_failure_for_score(cls, chat_key: str, config: dict = None):
        """
        记录主动对话失败（无人回复）- 仅用于评分系统

        Args:
            chat_key: 群聊唯一标识
            config: 插件配置（已废弃，保留参数兼容性，实际使用类变量）
        """

        if not cls._enable_adaptive_proactive:
            return

        state = cls.get_chat_state(chat_key)

        # 更新失败统计
        state["failed_interactions"] = state.get("failed_interactions", 0) + 1
        state["consecutive_successes"] = 0  # 重置连续成功

        # 获取当前评分（用于判断是否需要警告）
        current_score = state.get("interaction_score", 50)

        # 扣分

        decrease = cls._score_decrease_on_fail
        cls.update_interaction_score(chat_key, -decrease, "无人回复")

        # 非调试模式：在评分较低时给出警告
        if not cls._debug_mode and current_score <= 30:
            logger.warning(
                f"⚠️ [主动对话] 群{chat_key} - 互动评分较低({current_score}分)，主动对话响应不佳"
            )

    @classmethod
    def record_proactive_failure_for_score_internal(cls, chat_key: str):
        """
        🔧 内部版本：记录主动对话失败（无人回复）- 仅用于评分系统
        使用类变量，不需要传入 config 参数
        """
        cls.record_proactive_failure_for_score(chat_key)

    @classmethod
    def apply_score_decay(cls, config: dict = None):
        """
        应用评分衰减（每24小时执行一次）

        Args:
            config: 插件配置（已废弃，保留参数兼容性，实际使用类变量）
        """

        if not cls._enable_adaptive_proactive:
            return

        current_time = time.time()
        decay_interval = 24 * 3600  # 24小时
        decay_rate = cls._interaction_score_decay_rate

        # 统计衰减情况（非调试模式用于汇总）
        decay_count = 0

        for chat_key, state in cls._chat_states.items():
            last_decay = state.get("last_score_decay_time", 0)

            # 检查是否需要衰减
            if current_time - last_decay >= decay_interval:
                # 检查是否有新互动
                last_success = state.get("last_success_time", 0)
                last_user_msg = state.get("last_user_message_time", 0)

                # 如果24小时内没有任何互动，进行衰减
                if current_time - max(last_success, last_user_msg) >= decay_interval:
                    cls.update_interaction_score(
                        chat_key, -decay_rate, "24小时无互动自然衰减"
                    )
                    decay_count += 1

                # 更新衰减时间
                state["last_score_decay_time"] = current_time

        # 非调试模式：输出汇总信息（只在有衰减时）
        if not cls._debug_mode and decay_count > 0:
            logger.info(f"📉 [评分衰减] 已对 {decay_count} 个群聊执行24小时无互动衰减")

    @classmethod
    def apply_complaint_decay(cls, config: dict = None):
        """
        🆕 应用累积失败次数的时间自然衰减

        改进逻辑：
        1. 长时间没有新的失败，失败次数会逐渐减少
        2. 防止历史累积的失败次数影响当前的吐槽判断
        3. 更拟人化：偶尔的失败不会因为历史原因触发过度吐槽

        Args:
            config: 插件配置（已废弃，保留参数兼容性，实际使用类变量）
        """

        if not cls._enable_complaint_system:
            return

        current_time = time.time()
        # 每隔一段时间检查一次（默认6小时）
        check_interval = cls._complaint_decay_check_interval
        # 多久没有新失败就开始衰减（默认12小时）
        no_failure_threshold = cls._complaint_decay_no_failure_threshold
        # 每次衰减的数量（默认1次）
        decay_amount = cls._complaint_decay_amount

        for chat_key, state in cls._chat_states.items():
            try:
                last_check = state.get("last_complaint_decay_time", 0)

                # 检查是否需要衰减
                if current_time - last_check >= check_interval:
                    total_failures = state.get("total_proactive_failures", 0)

                    # 只有累积失败次数 > 0 才需要检查衰减
                    if total_failures > 0:
                        # 获取上次失败时间（通过 last_proactive_time 判断）
                        last_proactive_time = state.get("last_proactive_time", 0)
                        last_success_time = state.get("last_proactive_success_time", 0)

                        # 如果距离上次主动对话失败已经很久了（通过判断是否有新的成功）
                        # 或者长时间没有任何主动对话活动
                        time_since_last_activity = current_time - max(
                            last_proactive_time, last_success_time
                        )

                        if time_since_last_activity >= no_failure_threshold:
                            # 执行衰减
                            old_failures = total_failures
                            new_failures = max(0, total_failures - decay_amount)
                            state["total_proactive_failures"] = new_failures

                            if cls._debug_mode and new_failures != old_failures:
                                logger.info(
                                    f"🕐 [时间自然衰减] 群{chat_key} - "
                                    f"{time_since_last_activity / 3600:.1f}小时无主动对话活动，"
                                    f"累积失败次数: {old_failures} → {new_failures} (衰减-{decay_amount})"
                                )

                    # 更新检查时间
                    state["last_complaint_decay_time"] = current_time

            except Exception as e:
                logger.error(
                    f"[时间自然衰减] 处理群{chat_key}时出错: {e}", exc_info=True
                )

    @classmethod
    def get_score_level(cls, score: int) -> str:
        """
        根据评分获取等级描述

        Args:
            score: 互动评分

        Returns:
            等级描述
        """
        if score >= 80:
            return "热情群🔥"
        elif score >= 60:
            return "友好群😊"
        elif score >= 40:
            return "冷淡群😐"
        elif score >= 20:
            return "冰冷群🥶"
        else:
            return "死群💀"

    @classmethod
    def calculate_adaptive_parameters(cls, chat_key: str, config: dict = None) -> dict:
        """
        根据互动评分计算自适应参数

        ⚠️ 重要：此方法返回的是调整系数，不是最终值
        最终概率计算顺序：基础概率 → 时间段调整 → 自适应系数

        🔧 修复：扰动因子不再在此方法中应用，而是通过 get_effective_max_failures 方法
        在开始新一轮连续尝试时计算一次并保存到状态中

        Args:
            chat_key: 群聊唯一标识
            config: 插件配置（已废弃，保留参数兼容性，实际使用类变量）

        Returns:
            包含调整参数和系数的字典
        """

        if not cls._enable_adaptive_proactive:
            # 未启用自适应，返回原始参数（系数为1.0，不调整）
            base_max_failures = int(cls._proactive_max_consecutive_failures)
            if base_max_failures < 0:
                base_max_failures = 0

            # 🔧 修复：获取当前轮次的有效阈值（扰动因子在此处理）
            effective_max_failures = cls.get_effective_max_failures(
                chat_key, base_max_failures
            )

            return {
                "prob_multiplier": 1.0,  # 概率系数
                "silence_threshold": cls._proactive_silence_threshold,
                "cooldown_duration": cls._proactive_cooldown_duration,
                "max_failures": effective_max_failures,
                "score": 50,
                "level": "友好群😊",
            }

        state = cls.get_chat_state(chat_key)
        score = state.get("interaction_score", 50)

        # 基础参数（非概率参数直接计算）

        base_silence = cls._proactive_silence_threshold
        base_cooldown = cls._proactive_cooldown_duration
        base_max_failures = int(cls._proactive_max_consecutive_failures)

        # 根据评分等级计算调整系数
        if score >= 80:  # 🔥 热情群
            prob_multiplier = 1.8
            silence_multiplier = 0.5
            cooldown_multiplier = 0.33
            max_failures = min(3, base_max_failures + 1)
        elif score >= 60:  # 😊 友好群
            prob_multiplier = 1.0
            silence_multiplier = 1.0
            cooldown_multiplier = 1.0
            max_failures = base_max_failures
        elif score >= 40:  # 😐 冷淡群
            prob_multiplier = 0.5
            silence_multiplier = 1.5
            cooldown_multiplier = 1.5
            max_failures = max(1, base_max_failures - 1)
        elif score >= 20:  # 🥶 冰冷群
            prob_multiplier = 0.25
            silence_multiplier = 3.0
            cooldown_multiplier = 2.0
            max_failures = 1
        else:  # 💀 死群
            prob_multiplier = 0.1
            silence_multiplier = 6.0
            cooldown_multiplier = 4.0
            max_failures = 1

        # ⚠️ 冷却阈值不允许超过用户配置的最大连续失败次数
        max_failures = max(0, min(max_failures, base_max_failures))

        # 🔧 修复：获取当前轮次的有效阈值（扰动因子在此处理）
        effective_max_failures = cls.get_effective_max_failures(chat_key, max_failures)

        return {
            "prob_multiplier": prob_multiplier,  # ⚠️ 返回系数，不是最终值
            "silence_threshold": int(base_silence * silence_multiplier),
            "cooldown_duration": int(base_cooldown * cooldown_multiplier),
            "max_failures": effective_max_failures,
            "score": score,
            "level": cls.get_score_level(score),
        }

    @classmethod
    def get_effective_max_failures(cls, chat_key: str, base_max_failures: int) -> int:
        """
        获取当前轮次的有效最大失败阈值

        🔧 修复：扰动因子只在开始新一轮连续尝试时（consecutive_failures == 0）计算一次，
        并保存到状态中，直到进入冷却或成功时重置。

        Args:
            chat_key: 群聊唯一标识
            base_max_failures: 基础最大失败次数（已经过自适应调整）

        Returns:
            当前轮次的有效最大失败阈值
        """
        state = cls.get_chat_state(chat_key)
        consecutive_failures = state.get("consecutive_failures", 0)
        current_effective = state.get("current_effective_max_failures", -1)

        # 获取扰动因子配置
        perturb = cls._proactive_failure_threshold_perturbation
        perturb = max(0.0, min(1.0, perturb))

        # 如果扰动因子为0，直接返回基础值（不启用扰动功能）
        if perturb <= 0.0:
            return base_max_failures

        # 如果当前没有连续失败（新一轮开始），计算并保存新的有效阈值
        if consecutive_failures == 0 or current_effective < 0:
            # 使用 Beta 分布实现扰动：perturb 越大，越偏向小值
            # Beta(1, 1+k) 其中 k = perturb * 5，k越大分布越偏向0
            if base_max_failures > 0:
                # 计算 Beta 分布参数，perturb 越大，beta 参数越大，分布越偏向小值
                alpha = 1.0
                beta_param = 1.0 + perturb * 5.0  # perturb=1 时 beta=6，强烈偏向小值

                # 生成 0-1 之间的随机数，偏向小值
                random_ratio = random.betavariate(alpha, beta_param)

                # 映射到 1 ~ base_max_failures 的整数（最小为1，确保至少有一次尝试机会）
                effective = round(random_ratio * base_max_failures)
                effective = max(1, min(effective, base_max_failures))
            else:
                effective = base_max_failures

            state["current_effective_max_failures"] = effective

            if cls._debug_mode:
                logger.info(
                    f"[扰动因子] 群{chat_key} - 新一轮开始，"
                    f"基础阈值={base_max_failures}, 扰动因子={perturb:.2f}, "
                    f"本轮有效阈值={effective}"
                )

            return effective

        # 已有连续失败，返回之前计算的有效阈值
        # 但如果之前保存的值大于当前基础值，使用当前基础值（防止配置变更后阈值过高）
        return min(current_effective, base_max_failures)

    @classmethod
    def generate_complaint_prompt(cls, chat_key: str, config: dict) -> dict:
        """
        🔧 修复：生成吐槽提示词（根据累积失败次数和评分）

        改进：
        1. 使用 total_proactive_failures（累积失败次数）而不是 consecutive_failures
        2. 返回字典结构，包含是否触发、吐槽等级、提示词等信息
        3. 如果触发吐槽，应该优先发送吐槽信息，而不是普通主动对话+吐槽提示词

        Args:
            chat_key: 群聊唯一标识
            config: 插件配置

        Returns:
            字典结构：
            {
                "triggered": bool,  # 是否触发吐槽
                "level": str,  # 吐槽等级（"light"/"medium"/"strong"）
                "prompt": str,  # 吐槽提示词
                "priority": bool,  # 是否优先发送吐槽（True=只发吐槽，False=普通对话+吐槽提示）
                "failure_count": int  # 当前累积失败次数
            }
        """
        # 默认返回值（未触发）
        default_result = {
            "triggered": False,
            "level": "none",
            "prompt": "",
            "priority": False,
            "failure_count": 0,
        }

        if not cls._enable_complaint_system:
            return default_result

        state = cls.get_chat_state(chat_key)
        # 🔧 修复：使用累积失败次数而不是连续失败次数
        total_failures = state.get("total_proactive_failures", 0)

        # 🆕 v1.2.2-hotfix.1: 感知普通对话活跃度
        # 若近10分钟内有普通对话回复，说明群里并不冷清，应调整吐槽概率和文案
        _normal_recent_threshold = 600  # 10分钟
        _last_normal_reply_time = state.get("last_normal_reply_time", 0)
        _normal_reply_recency = time.time() - _last_normal_reply_time
        group_is_actively_chatting = (
            _last_normal_reply_time > 0
            and _normal_reply_recency < _normal_recent_threshold
        )

        # 根据配置的阈值决定是否触发吐槽

        complaint_threshold = cls._complaint_trigger_threshold
        if total_failures < complaint_threshold:
            default_result["failure_count"] = total_failures
            return default_result

        # 获取各等级吐槽的触发次数和概率

        light_threshold = cls._complaint_level_light
        medium_threshold = cls._complaint_level_medium
        strong_threshold = cls._complaint_level_strong

        # 按从高到低的顺序检查（优先匹配更严重的等级）
        if total_failures >= strong_threshold:
            # 强烈吐槽
            complaint_prob = cls._complaint_probability_strong
            # 🆕 v1.2.2-hotfix.1: 群里普通对话活跃时降低概率（群没冷清，只是没理主动话）
            if group_is_actively_chatting:
                complaint_prob *= 0.7
            roll = random.random()
            if (
                roll > complaint_prob
            ):  # 🔧 修复：roll > prob 表示不触发，roll <= prob 表示触发
                default_result["failure_count"] = total_failures
                return default_result
            # 🆕 v1.2.2-hotfix.1: 根据群活跃状态切换文案
            if group_is_actively_chatting:
                strong_prompt = (
                    "\n\n【情绪提示】你已经主动说了{0}次话都没人回你，但群里其实还有人在聊别的。"
                    "你可以用有点委屈或者自嘲的方式表达出「感觉被忽视了」，"
                    "而不是说群里冷清——因为明显群里有人，只是没来找你聊。"
                    "保持你的性格特点，可以稍微委屈或幽默，但不要过于消极。"
                ).format(total_failures)
            else:
                strong_prompt = (
                    "\n\n【情绪提示】你已经连续主动说了{0}次话都没人回复，感觉有些受伤。"
                    "你可以用比较明显的方式表达委屈或无奈，"
                    "比如说要安静一段时间、反思自己、或者干脆潜水。"
                    "保持你的性格特点，可以幽默自嘲，也可以稍微委屈，但不要过于消极。"
                ).format(total_failures)
            return {
                "triggered": True,
                "level": "strong",
                "prompt": strong_prompt,
                "priority": True,  # 🔧 修复：强烈吐槽优先发送
                "failure_count": total_failures,
            }
        elif total_failures >= medium_threshold:
            # 明显吐槽
            complaint_prob = cls._complaint_probability_medium
            # 🆕 v1.2.2-hotfix.1: 群里普通对话活跃时降低概率
            if group_is_actively_chatting:
                complaint_prob *= 0.5
            roll = random.random()
            if (
                roll > complaint_prob
            ):  # 🔧 修复：roll > prob 表示不触发，roll <= prob 表示触发
                default_result["failure_count"] = total_failures
                return default_result
            # 🆕 v1.2.2-hotfix.1: 根据群活跃状态切换文案
            if group_is_actively_chatting:
                medium_prompt = (
                    "\n\n【情绪提示】你已经主动说了{0}次话了，但没有人回你——不过群里有人在聊天。"
                    "你可以稍微感慨一下感觉大家都在聊，但没有人来找你，语气可以带一点小撒娇或者幽默。"
                    "不要说群里没人，因为明显有人，只是没理你。"
                ).format(total_failures)
            else:
                medium_prompt = (
                    "\n\n【情绪提示】你已经连续主动说了{0}次话都没人理会。"
                    "你可以用稍微明显一点的方式表达出被忽视的感觉，"
                    "但仍然保持幽默感，不要太过严肃或负面。"
                    "可以用玩笑的方式吐槽一下，或者假装不在意地换个新话题。"
                ).format(total_failures)
            return {
                "triggered": True,
                "level": "medium",
                "prompt": medium_prompt,
                "priority": True,  # 🔧 修复：明显吐槽优先发送
                "failure_count": total_failures,
            }
        elif total_failures >= light_threshold:
            # 轻度吐槽
            complaint_prob = cls._complaint_probability_light
            # 🆕 v1.2.2-hotfix.1: 群里普通对话活跃时降低概率
            if group_is_actively_chatting:
                complaint_prob *= 0.5
            roll = random.random()
            if (
                roll > complaint_prob
            ):  # 🔧 修复：roll > prob 表示不触发，roll <= prob 表示触发
                default_result["failure_count"] = total_failures
                return default_result
            # 🆕 v1.2.2-hotfix.1: 根据群活跃状态切换文案
            if group_is_actively_chatting:
                light_prompt = (
                    "\n\n【情绪提示】你刚才主动说了一句话，但似乎没什么人回应——不过群里其实有人在聊。"
                    "你可以用轻松的语气稍微说一下感觉大家都在聊但没来找你，或者自然换个话题。"
                    "不要过度戏剧化，保持轻松自然的感觉。"
                )
            else:
                light_prompt = (
                    "\n\n【情绪提示】你刚才主动说了一句话，但似乎没什么人回应。"
                    "你可以用轻松幽默的语气稍微提一下这件事，或者自然地换个话题。"
                    "不要过度戏剧化，保持轻松自然的感觉。"
                )
            return {
                "triggered": True,
                "level": "light",
                "prompt": light_prompt,
                "priority": True,  # 🔧 修复：轻度吐槽也优先发送
                "failure_count": total_failures,
            }
        else:
            # 未达到任何吐槽等级的阈值
            default_result["failure_count"] = total_failures
            return default_result

    # ========== 检查逻辑 ==========

    @classmethod
    def is_group_enabled(cls, chat_key: str, config: dict = None) -> bool:
        """只向本次加载后收到过真实事件的群发送，不猜测历史会话属于哪个账号。"""
        platform, kind, local_id = split_key(chat_key)
        meta = cls._platform_meta.get(chat_key)
        if kind != "group" or not meta or not cls._group_policy:
            return False
        if meta["platform_name"] != platform or meta["chat_id"] != local_id:
            return False
        origin = meta["origin"]
        if not origin.startswith(str(meta["platform_id"]) + ":GroupMessage:"):
            return False
        group = raw_id(local_id)
        return cls._group_policy.allows(group, origin) and (
            not cls._proactive_enabled_groups or group in cls._proactive_enabled_groups
        )

    @classmethod
    def should_trigger_proactive_chat(
        cls, chat_key: str, config: dict
    ) -> Tuple[bool, str]:
        """
        判断是否应该触发主动对话

        Args:
            chat_key: 群聊唯一标识
            config: 插件配置

        Returns:
            (是否应该触发, 原因说明)
        """
        state = cls.get_chat_state(chat_key)
        current_time = time.time()

        # 0. 🆕 检查群聊白名单
        if not cls.is_group_enabled(chat_key):
            return False, "当前群聊不在白名单中"

        # 1. 检查是否在冷却期
        if cls.is_in_cooldown(chat_key):
            remaining = int(state["cooldown_until"] - current_time)
            return False, f"在冷却期（剩余{remaining}秒）"

        # 🆕 v1.2.2-hotfix.1: 普通对话冷静期检查
        # 若AI刚刚通过普通对话流程回复了群里，则跳过本次主动对话触发
        # 避免「刚回完消息又主动发言」的奇怪体验
        _normal_reply_cooldown = cls._proactive_normal_reply_cooldown
        if _normal_reply_cooldown > 0:
            _last_normal_reply = state.get("last_normal_reply_time", 0)
            if _last_normal_reply > 0:
                _normal_elapsed = int(current_time - _last_normal_reply)
                if _normal_elapsed < _normal_reply_cooldown:
                    return (
                        False,
                        f"普通对话冷静期未到（{_normal_elapsed}/{_normal_reply_cooldown}秒）",
                    )

        # 🆕 v1.2.0 获取自适应参数（根据互动评分调整）
        adaptive_params = cls.calculate_adaptive_parameters(chat_key)
        silence_threshold = adaptive_params["silence_threshold"]
        prob_multiplier = adaptive_params["prob_multiplier"]

        # 2. 检查沉默时长（使用自适应阈值）
        silence_duration = int(current_time - state["last_bot_reply_time"])

        if silence_duration < silence_threshold:
            return False, f"沉默时长不足（{silence_duration}/{silence_threshold}秒）"

        # 3. 检查用户活跃度

        require_user_activity = cls._proactive_require_user_activity
        if require_user_activity:
            if not cls.check_user_activity(chat_key):
                state = cls.get_chat_state(chat_key)
                min_messages = cls._proactive_min_user_messages
                if cls._debug_mode:
                    logger.info(
                        f"[主动对话检查] 群{chat_key} - 用户活跃度不足 "
                        f"(消息数={state['user_message_count']}, 最小要求={min_messages})"
                    )
                return False, "用户活跃度不足"
        else:
            if cls._debug_mode:
                logger.info(
                    f"[主动对话检查] 群{chat_key} - 已禁用用户活跃度检查，允许无用户消息时触发"
                )

        # 4. 计算有效概率（正确的顺序）
        # 步骤1: 获取用户配置的基础概率

        base_prob = cls._proactive_probability

        # 步骤2: 应用时间段调整（包括禁用时段检查，最高优先级）
        time_adjusted_prob = cls.calculate_effective_probability(base_prob, config)

        # 如果禁用时段返回0，直接返回
        if time_adjusted_prob <= 0:
            return False, "当前时段已禁用"

        # 步骤3: 应用自适应系数
        final_prob = time_adjusted_prob * prob_multiplier

        # 限制在合理范围内（最高90%）
        final_prob = min(0.9, max(0.0, final_prob))

        # 记录调试信息

        if cls._debug_mode and cls._enable_adaptive_proactive:
            logger.info(
                f"📊 [自适应参数] 群{chat_key} - {adaptive_params['level']} "
                f"评分={adaptive_params['score']}, "
                f"基础概率={base_prob:.2f} → 时间调整={time_adjusted_prob:.2f} → "
                f"自适应系数×{prob_multiplier:.2f} → 最终概率={final_prob:.2f}, "
                f"沉默阈值={silence_threshold}秒, 最大尝试={adaptive_params['max_failures']}次"
            )

        # 5. 概率判断
        roll = random.random()
        if roll >= final_prob:
            return False, f"未通过概率筛选（{roll:.2f} >= {final_prob:.2f}）"

        return True, f"触发成功（{roll:.2f} < {final_prob:.2f}）"

    @classmethod
    def check_user_activity(cls, chat_key: str, config: dict = None) -> bool:
        """
        检查用户活跃度

        注意：此方法仅在 proactive_require_user_activity 为 True 时被调用。
        当该配置为 False 时，should_trigger_proactive_chat 会直接跳过此检查，
        允许在没有用户消息时也触发主动对话。

        Args:
            chat_key: 群聊唯一标识
            config: 插件配置（已废弃，保留参数兼容性，实际使用类变量）

        Returns:
            是否满足活跃度要求
        """
        state = cls.get_chat_state(chat_key)
        current_time = time.time()

        # 如果开启了用户活跃度检测，必须要求有用户消息
        # 如果没有用户消息记录，不满足活跃度要求
        if state["user_message_count"] == 0:
            if cls._debug_mode:
                logger.info(
                    f"[用户活跃度检查] 群{chat_key} - 用户消息数为0，不满足活跃度要求"
                )
            return False

        # 检查是否满足最小消息数要求

        min_messages = cls._proactive_min_user_messages
        if state["user_message_count"] < min_messages:
            if cls._debug_mode:
                logger.info(
                    f"[用户活跃度检查] 群{chat_key} - 用户消息数({state['user_message_count']})"
                    f"小于最小要求({min_messages})，不满足活跃度要求"
                )
            return False

        # 检查活跃时间窗口

        activity_window = cls._proactive_user_activity_window
        recent_messages = [
            ts
            for ts in state["user_message_timestamps"]
            if current_time - ts <= activity_window
        ]

        # 确保时间戳列表和消息计数一致（双重检查）
        if len(recent_messages) < min_messages:
            if cls._debug_mode:
                logger.info(
                    f"[用户活跃度检查] 群{chat_key} - 时间窗口内消息数({len(recent_messages)})"
                    f"小于最小要求({min_messages})，不满足活跃度要求"
                )
            return False

        # 确保 user_message_count 和 user_message_timestamps 一致
        # 如果时间戳数量少于消息计数，说明可能有数据不一致，以时间戳为准
        if len(state["user_message_timestamps"]) < state["user_message_count"]:
            logger.warning(
                f"[用户活跃度检查] 群{chat_key} - 数据不一致："
                f"消息计数({state['user_message_count']}) > 时间戳数量({len(state['user_message_timestamps'])})，"
                f"以时间戳为准"
            )
            if len(recent_messages) < min_messages:
                return False

        logger.info(
            f"[用户活跃度检查] 群{chat_key} - ✅ 满足活跃度要求 "
            f"(消息数={state['user_message_count']}, 时间窗口内={len(recent_messages)})"
        )
        return True

    # ========== 时间段控制 ==========

    @classmethod
    def calculate_effective_probability(
        cls, base_prob: float, config: dict = None
    ) -> float:
        """
        计算有效概率（考虑时间段和过渡）

        🆕 v1.1.0: 支持动态时间段调整

        优先级规则：
        1. 原有禁用时段（proactive_enable_quiet_time）- 最高优先级，完全禁用
        2. 动态时间段调整（enable_dynamic_proactive_probability）- 调整概率系数
        3. 基础概率

        Args:
            base_prob: 基础概率
            config: 插件配置（已废弃，保留参数兼容性，实际使用类变量）

        Returns:
            有效概率 (0.0 - 1.0)
        """
        current_time = datetime.now()

        # ========== 第一优先级：原有禁用时段（向后兼容） ==========

        if cls._proactive_enable_quiet_time:
            try:
                transition_factor = cls.get_transition_factor(current_time)

                if transition_factor < 1e-9:
                    # 在禁用时段内，直接返回0（完全禁用）
                    if cls._debug_mode:
                        logger.info(
                            "[主动对话-时间控制] 在禁用时段内，概率=0（禁用时段优先级最高）"
                        )
                    return 0.0
                elif transition_factor < 1.0:
                    # 在过渡期，先应用过渡系数
                    original_prob = base_prob
                    base_prob = base_prob * transition_factor
                    if cls._debug_mode:
                        logger.info(
                            f"[主动对话-时间控制] 在禁用时段过渡期，"
                            f"原始概率={original_prob:.2f}, 过渡系数={transition_factor:.2f}, "
                            f"调整后概率={base_prob:.2f}"
                        )
            except Exception as e:
                logger.error(f"[时间段计算-禁用时段] 发生错误: {e}", exc_info=True)

        # ========== 第二优先级：动态时间段调整 ==========

        if cls._enable_dynamic_proactive_probability:
            try:
                # 动态导入以避免循环依赖
                from .time_period_manager import TimePeriodManager

                # 解析时间段配置（使用静默模式，避免重复输出日志）
                periods_json = cls._proactive_time_periods
                periods = TimePeriodManager.parse_time_periods(
                    periods_json, silent=True
                )

                if periods:
                    # 计算时间系数
                    time_factor = TimePeriodManager.calculate_time_factor(
                        current_time=current_time,
                        periods_config=periods,
                        transition_minutes=cls._proactive_time_transition_minutes,
                        min_factor=cls._proactive_time_min_factor,
                        max_factor=cls._proactive_time_max_factor,
                        use_smooth_curve=cls._proactive_time_use_smooth_curve,
                    )

                    # 应用时间系数
                    original_prob = base_prob
                    base_prob = base_prob * time_factor

                    # 确保在0-1范围内
                    base_prob = max(0.0, min(1.0, base_prob))

                    if abs(time_factor - 1.0) > 1e-9 and cls._debug_mode:
                        logger.info(
                            f"[主动对话-动态时间调整] "
                            f"原始概率={original_prob:.2f}, 时间系数={time_factor:.2f}, "
                            f"最终概率={base_prob:.2f}"
                        )
            except ImportError:
                logger.warning(
                    "[主动对话-动态时间调整] TimePeriodManager未导入，跳过时间调整"
                )
            except Exception as e:
                logger.error(f"[主动对话-动态时间调整] 发生错误: {e}", exc_info=True)

        return base_prob

    @classmethod
    def get_transition_factor(
        cls, current_time: datetime, config: dict = None
    ) -> float:
        """
        获取过渡系数

        Args:
            current_time: 当前时间
            config: 插件配置（已废弃，保留参数兼容性，实际使用类变量）

        Returns:
            过渡系数 (0.0 - 1.0)
        """
        # 解析配置的时间

        quiet_start = cls.parse_time_config(cls._proactive_quiet_start)
        quiet_end = cls.parse_time_config(cls._proactive_quiet_end)
        transition_minutes = cls._proactive_transition_minutes

        # 转换为分钟数
        current_minutes = current_time.hour * 60 + current_time.minute
        quiet_start_minutes = quiet_start[0] * 60 + quiet_start[1]
        quiet_end_minutes = quiet_end[0] * 60 + quiet_end[1]

        # 处理跨天情况（例如 23:00 - 07:00）
        is_cross_day = quiet_start_minutes > quiet_end_minutes

        if is_cross_day:
            # 跨天情况
            in_quiet_period = (
                current_minutes >= quiet_start_minutes
                or current_minutes < quiet_end_minutes
            )
        else:
            # 不跨天情况
            in_quiet_period = quiet_start_minutes <= current_minutes < quiet_end_minutes

        # 如果在禁用时段内
        if in_quiet_period:
            return 0.0

        # 计算过渡期
        transition_start = quiet_start_minutes - transition_minutes
        transition_end = (
            quiet_end_minutes + transition_minutes
        ) % 1440  # 1440 = 24 * 60

        # 进入禁用时段的过渡期（概率从1降到0）
        if is_cross_day:
            # 跨天情况的过渡期判断
            in_transition_in = (
                transition_start >= 0
                and transition_start <= current_minutes < quiet_start_minutes
            ) or (
                transition_start < 0
                and (
                    current_minutes >= (1440 + transition_start)
                    or current_minutes < quiet_start_minutes
                )
            )
        else:
            in_transition_in = transition_start <= current_minutes < quiet_start_minutes

        if in_transition_in:
            # 计算过渡进度
            if transition_start < 0:
                dist_from_start = (
                    (current_minutes - (1440 + transition_start))
                    if current_minutes < quiet_start_minutes
                    else (current_minutes - transition_start)
                )
            else:
                dist_from_start = current_minutes - transition_start
            progress = dist_from_start / transition_minutes
            return 1.0 - progress  # 从1降到0

        # 离开禁用时段的过渡期（概率从0升到1）
        if is_cross_day:
            in_transition_out = quiet_end_minutes <= current_minutes < transition_end
        else:
            in_transition_out = quiet_end_minutes <= current_minutes < transition_end

        if in_transition_out:
            # 计算过渡进度
            dist_from_end = current_minutes - quiet_end_minutes
            progress = dist_from_end / transition_minutes
            return progress  # 从0升到1

        # 正常时段
        return 1.0

    @classmethod
    def parse_time_config(cls, time_str: str) -> Tuple[int, int]:
        """
        解析时间配置字符串

        Args:
            time_str: 时间字符串，格式为 "HH:MM"

        Returns:
            (小时, 分钟)
        """
        try:
            parts = time_str.split(":")
            hour = int(parts[0])
            minute = int(parts[1]) if len(parts) > 1 else 0
            return (hour, minute)
        except Exception as e:
            logger.error(f"[时间解析] 无法解析时间字符串 '{time_str}': {e}")
            return (0, 0)

    # ========== 🆕 v1.2.0 虚拟事件创建 ==========

    @classmethod
    async def _background_check_loop(
        cls, context: Context, config_getter, plugin_instance
    ):
        """
        后台检查循环（主逻辑）

        Args:
            context: AstrBot Context对象
            config_getter: 配置获取器（插件实例或配置字典）
            plugin_instance: 插件实例
        """
        if cls._debug_mode:
            logger.info("🔄 [主动对话后台任务] 已启动")

        # 记录当前 task 身份，防止类被重复加载后旧循环继续运行
        _own_task = asyncio.current_task()

        # 🆕 v1.2.0 定期保存和衰减计时器
        last_save_time = time.time()
        last_decay_time = time.time()
        save_interval = 300  # 每5分钟保存一次
        decay_interval = 3600  # 每小时检查一次衰减

        while cls._is_running and cls._background_task is _own_task:
            try:
                # 获取当前配置
                if hasattr(config_getter, "config"):
                    config = config_getter.config
                else:
                    config = config_getter

                # 获取检查间隔

                check_interval = cls._proactive_check_interval

                # 等待下次检查
                await asyncio.sleep(check_interval)

                # 🆕 v1.2.0 定期保存状态（防止崩溃丢失数据）
                current_time = time.time()
                if current_time - last_save_time >= save_interval:
                    cls._save_states_to_disk()
                    last_save_time = current_time
                    if cls._debug_mode:
                        logger.info("💾 [自动保存] 主动对话状态已保存")

                # 🆕 v1.2.0 定期执行评分衰减
                if current_time - last_decay_time >= decay_interval:
                    cls.apply_score_decay()
                    cls.apply_complaint_decay()  # 🆕 同时执行累积失败次数的时间衰减
                    last_decay_time = current_time

                # 遍历所有群聊状态
                for chat_key in list(cls._chat_states.keys()):
                    try:
                        current_time = time.time()

                        # 🆕 v1.2.0 获取自适应参数（根据互动评分调整）
                        adaptive_params = cls.calculate_adaptive_parameters(chat_key)
                        max_failures = adaptive_params["max_failures"]
                        cooldown_duration = adaptive_params["cooldown_duration"]

                        # 固定参数

                        boost_duration = cls._proactive_temp_boost_duration

                        # ========== 连续尝试机制：检测维持期是否结束且未触发AI回复 ==========
                        state = cls.get_chat_state(chat_key)

                        in_retry_sequence = (
                            int(state.get("proactive_attempts_count", 0)) > 0
                        )

                        # 判断临时提升是否仍然有效
                        boost_info = cls._temp_probability_boost.get(chat_key)
                        boost_active = False
                        if boost_info and isinstance(boost_info, dict):
                            boost_active = current_time < float(
                                boost_info.get("boost_until", 0)
                            )

                        # 如果处于连续尝试序列中且临时提升仍然有效，则在维持期内不再触发新的主动对话
                        if in_retry_sequence and boost_active:
                            if cls._debug_mode:
                                logger.info(
                                    f"[连续尝试] 群{chat_key} 处于维持期内，跳过本轮should_trigger检查"
                                )
                            continue

                        # 如果处于连续尝试序列中，但临时提升已过期（且未被上层在AI决定回复时清理）
                        if in_retry_sequence and not boost_active:
                            # 结合 last_proactive_time + 配置的维持时长，双重判断避免错判
                            last_pt = float(state.get("last_proactive_time", 0))
                            if last_pt > 0 and current_time >= last_pt + boost_duration:
                                # 视为一次失败尝试
                                cls.record_proactive_failure(
                                    chat_key, max_failures, cooldown_duration, config
                                )

                                # 若进入冷却，跳过本轮
                                if cls.is_in_cooldown(chat_key):
                                    # 确保临时提升关闭、连续尝试清零
                                    try:
                                        cls.deactivate_temp_probability_boost(
                                            chat_key, "失败达到上限，进入冷却"
                                        )
                                    except Exception:
                                        pass
                                    state["proactive_attempts_count"] = 0
                                    continue

                                # 未达上限：立即进行下一次连续尝试（不再依赖沉默阈值）
                                try:
                                    # 连续尝试也需尊重白名单与禁用时段（有效概率>0）
                                    if not cls.is_group_enabled(chat_key):
                                        if cls._debug_mode:
                                            logger.info(
                                                f"[连续尝试] 群{chat_key} 不在白名单，跳过连续尝试"
                                            )
                                        continue

                                    base_prob = cls._proactive_probability
                                    eff_prob = cls.calculate_effective_probability(
                                        base_prob
                                    )
                                    if eff_prob <= 0:
                                        logger.info(
                                            f"[连续尝试] 群{chat_key} 处于禁用/极低时段，跳过本次连续尝试"
                                        )
                                        continue

                                    await cls.trigger_proactive_chat(
                                        context, config, plugin_instance, chat_key
                                    )
                                    # 进入下一轮后，继续处理下一个群
                                    continue
                                except Exception as e:
                                    logger.error(
                                        f"[连续尝试] 触发下一次主动对话失败: {e}",
                                        exc_info=True,
                                    )

                        # 检查是否应该触发主动对话
                        should_trigger, reason = cls.should_trigger_proactive_chat(
                            chat_key, config
                        )

                        if should_trigger:
                            # 触发主动对话
                            await cls.trigger_proactive_chat(
                                context, config, plugin_instance, chat_key
                            )
                        else:
                            # 如果未通过概率筛选，重置计时器
                            if "未通过概率筛选" in reason:
                                state = cls.get_chat_state(chat_key)
                                state["last_bot_reply_time"] = time.time()
                                if cls._debug_mode:
                                    logger.info(
                                        f"[主动对话检查] 群{chat_key} - {reason}，重置计时器"
                                    )

                    except Exception as e:
                        logger.error(
                            f"[主动对话检查] 群{chat_key} 检查失败: {e}",
                            exc_info=True,
                        )

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[主动对话后台任务] 发生错误: {e}", exc_info=True)

        cls._is_running = False
        cls._background_task = None

        logger.info("🛑 [主动对话后台任务] 已停止")

    @classmethod
    async def trigger_proactive_chat(
        cls,
        context: Context,
        config: dict,
        plugin_instance,
        chat_key: str,
    ):
        """
        触发主动对话（从后台任务调用）

        Args:
            context: AstrBot Context对象
            config: 插件配置
            plugin_instance: 插件实例（ChatPlus实例）
            chat_key: 群聊唯一标识
        """
        try:
            logger.info(f"✨ [主动对话触发] 群{chat_key} - 开始生成主动话题")

            # 从 chat_key 解析出基本信息
            # 注意：chat_key中存储的是platform_name（平台类型），但我们需要platform_id（适配器实例ID）
            if not cls.is_group_enabled(chat_key):
                return
            meta = cls._platform_meta[chat_key]
            platform_id = meta["platform_id"]
            platform_name_from_key, _, chat_id = split_key(chat_key)
            platform_display_name = meta["platform_name"]
            is_private = False

            await cls._process_proactive_chat_simplified(
                context=context,
                config=config,
                plugin_instance=plugin_instance,
                platform_id=platform_id,  # 🔧 修复：传递platform_id而不是platform_name
                platform_name=platform_display_name or platform_name_from_key,
                is_private=is_private,
                chat_id=chat_id,
                chat_key=chat_key,
            )

        except Exception as e:
            logger.error(f"[主动对话触发] 群{chat_key} 发生错误: {e}", exc_info=True)

    @classmethod
    async def _resolve_self_name_from_platform(
        cls,
        context: Context,
        platform_id: str,
        self_id: str,
    ) -> Optional[str]:
        """
        在无 event 的主动对话场景中，通过 context.platform_manager 找到对应
        platform 实例的 bot 客户端，委托 IdentityPromptBuilder 解析自身名称。
        """
        try:
            pm = getattr(context, "platform_manager", None)
            if pm is None:
                return None
            platform_insts = getattr(pm, "platform_insts", None)
            if not platform_insts:
                return None
            for platform in platform_insts:
                try:
                    meta = platform.meta() if hasattr(platform, "meta") else None
                    pid = str(getattr(meta, "id", "") or "") if meta else ""
                    if pid != platform_id:
                        continue
                    client = platform.get_client() if hasattr(platform, "get_client") else None
                    if client is None:
                        continue
                    return await IdentityPromptBuilder.resolve_self_name_async(bot=client, self_id=self_id)
                except Exception:
                    continue
        except Exception:
            pass
        return None

    @classmethod
    async def _process_proactive_chat_simplified(
        cls,
        context: Context,
        config: dict,
        plugin_instance,
        platform_id: str,  # 🔧 修复：使用platform_id而不是platform_name
        platform_name: str,
        is_private: bool,
        chat_id: str,
        chat_key: str,
    ):
        """
        处理主动对话（简化版，复用主流程逻辑）

        流程：
        1. 构造系统提示词（作为"用户消息"）
        2. 提取历史上下文（复用 ContextManager）
        3. 格式化上下文（复用 ContextManager.format_context_for_ai）
        4. 注入记忆、工具、情绪（复用相关逻辑）
        5. 调用AI生成回复（复用 ReplyHandler 逻辑）
        6. 发送回复
        7. 保存历史（保存系统提示词和AI回复）
        """
        try:
            # 动态导入
            from .context_manager import ContextManager
            from . import history_record
            from .message_cleaner import MessageCleaner
            from .memory_injector import MemoryInjector

            debug_mode = cls._debug_mode

            # ========== 🆕 并发保护：检查普通对话是否正在处理此会话（使用循环等待+锁机制）==========
            # 如果有普通对话正在处理，循环等待直到完成或超时
            # 🔒 使用锁保护检查-标记流程，避免与普通消息处理产生竞态条件
            _waited_for_normal_flow = False
            if hasattr(plugin_instance, "processing_sessions") and hasattr(
                plugin_instance, "concurrent_lock"
            ):
                # 使用与普通消息并发保护相同的配置
                max_wait_loops = getattr(
                    plugin_instance, "concurrent_wait_max_loops", 10
                )
                wait_interval = getattr(
                    plugin_instance, "concurrent_wait_interval", 1.0
                )

                async def _active_wait_window_count() -> int:
                    """普通回复已通过概率并正在等待窗口时，也视为普通流程占用。"""
                    try:
                        windows = getattr(plugin_instance, "_group_wait_windows", {})
                        if not windows:
                            return 0
                        lock = getattr(plugin_instance, "_group_wait_window_lock", None)
                        if lock is not None:
                            async with lock:
                                return sum(
                                    1
                                    for key in windows.keys()
                                    if isinstance(key, tuple)
                                    and len(key) >= 1
                                    and str(key[0]) == str(chat_id)
                                )
                        return sum(
                            1
                            for key in windows.keys()
                            if isinstance(key, tuple)
                            and len(key) >= 1
                            and str(key[0]) == str(chat_id)
                        )
                    except Exception as wait_window_err:
                        logger.warning(
                            f"[主动对话-并发保护] 检查等待窗口占用失败（降级：按无窗口继续）: {wait_window_err}"
                        )
                        return 0

                def _register_proactive_owner_locked():
                    if hasattr(plugin_instance, "proactive_processing_sessions"):
                        plugin_instance.proactive_processing_sessions[
                            chat_id
                        ] = time.time()
                    if hasattr(plugin_instance, "_chat_flow_owners"):
                        plugin_instance._chat_flow_owners[chat_id] = {
                            "owner": "proactive",
                            "processing_id": f"proactive_{chat_id}_{int(time.time() * 1000)}",
                            "started_at": time.time(),
                        }

                for loop_count in range(max_wait_loops):
                    active_wait_windows = await _active_wait_window_count()
                    # 🔒 获取锁进行原子性检查和标记
                    async with plugin_instance.concurrent_lock:
                        flow_owner = getattr(
                            plugin_instance, "_chat_flow_owners", {}
                        ).get(chat_id)
                        flow_owner_busy = bool(flow_owner)
                        # 检查是否有普通对话正在处理此会话
                        processing_in_chat = [
                            msg_id
                            for msg_id, cid in plugin_instance.processing_sessions.items()
                            if cid == chat_id
                        ]
                        normal_intents_in_chat = [
                            msg_id
                            for msg_id, cid in getattr(
                                plugin_instance, "_normal_flow_intent_sessions", {}
                            ).items()
                            if cid == chat_id
                        ]

                        if (
                            not processing_in_chat
                            and not normal_intents_in_chat
                            and not flow_owner_busy
                            and active_wait_windows <= 0
                        ):
                            # 没有普通对话在处理，立即标记主动对话并退出
                            _register_proactive_owner_locked()
                            if debug_mode:
                                logger.info(
                                    f"🔒 [主动对话-并发保护] 已注册会话 {chat_id} 的 flow owner=proactive"
                                )
                                logger.info(
                                    f"🔒 [主动对话-并发保护] 已标记会话 {chat_id} 为主动对话处理中"
                                )
                            break

                    # 🔓 释放锁后再进行等待（避免阻塞其他消息）
                    _waited_for_normal_flow = True
                    if loop_count == 0:
                        busy_parts = []
                        if processing_in_chat:
                            busy_parts.append(f"{len(processing_in_chat)} 条普通消息")
                        if normal_intents_in_chat:
                            busy_parts.append(
                                f"{len(normal_intents_in_chat)} 条普通流程意图"
                            )
                        if active_wait_windows:
                            busy_parts.append(f"{active_wait_windows} 个等待窗口")
                        if flow_owner_busy:
                            owner_name = (
                                flow_owner.get("owner", "unknown")
                                if isinstance(flow_owner, dict)
                                else "unknown"
                            )
                            busy_parts.append(f"owner={owner_name}")
                        logger.info(
                            f"🔒 [主动对话-并发保护] 会话 {chat_id} 正忙（{', '.join(busy_parts) or '未知占用'}），"
                            f"开始等待（最多 {max_wait_loops} 次，每次 {wait_interval} 秒）..."
                        )

                    await asyncio.sleep(wait_interval)

                    if debug_mode:
                        logger.info(
                            f"  [主动对话-并发等待] 第 {loop_count + 1}/{max_wait_loops} 次检测..."
                        )
                else:
                    # 循环结束后再做一次最终检查：若已经释放，则注册主动 owner；否则跳过本次主动对话。
                    active_wait_windows = await _active_wait_window_count()
                    async with plugin_instance.concurrent_lock:
                        flow_owner = getattr(
                            plugin_instance, "_chat_flow_owners", {}
                        ).get(chat_id)
                        flow_owner_busy = bool(flow_owner)
                        still_processing = [
                            msg_id
                            for msg_id, cid in plugin_instance.processing_sessions.items()
                            if cid == chat_id
                        ]
                        still_intents = [
                            msg_id
                            for msg_id, cid in getattr(
                                plugin_instance, "_normal_flow_intent_sessions", {}
                            ).items()
                            if cid == chat_id
                        ]
                        if (
                            not still_processing
                            and not still_intents
                            and not flow_owner_busy
                            and active_wait_windows <= 0
                        ):
                            _register_proactive_owner_locked()
                            if debug_mode:
                                logger.info(
                                    f"🔒 [主动对话-并发保护] 等待结束后已注册会话 {chat_id} 的 flow owner=proactive"
                                )
                        else:
                            busy_parts = []
                            if still_processing:
                                busy_parts.append(f"{len(still_processing)} 条普通消息")
                            if still_intents:
                                busy_parts.append(
                                    f"{len(still_intents)} 条普通流程意图"
                                )
                            if active_wait_windows:
                                busy_parts.append(f"{active_wait_windows} 个等待窗口")
                            if flow_owner_busy:
                                owner_name = (
                                    flow_owner.get("owner", "unknown")
                                    if isinstance(flow_owner, dict)
                                    else "unknown"
                                )
                                busy_parts.append(f"owner={owner_name}")
                            logger.warning(
                                f"⚠️ [主动对话-并发保护] 等待 {max_wait_loops * wait_interval:.1f} 秒后会话仍忙"
                                f"（{', '.join(busy_parts) or '未知占用'}），跳过本次主动对话触发"
                            )
                            return
            elif hasattr(plugin_instance, "proactive_processing_sessions"):
                # 兜底：如果没有 concurrent_lock（旧版本），直接标记（不安全但保持兼容）
                plugin_instance.proactive_processing_sessions[chat_id] = time.time()
                if debug_mode:
                    logger.info(
                        "⚠️ [主动对话-并发保护] concurrent_lock 不存在，使用兜底标记（不安全）"
                    )

            if _waited_for_normal_flow:
                should_still_trigger, recheck_reason = cls.should_trigger_proactive_chat(
                    chat_key, config
                )
                if not should_still_trigger:
                    if "未通过概率筛选" in recheck_reason:
                        state = cls.get_chat_state(chat_key)
                        state["last_bot_reply_time"] = time.time()
                    logger.info(
                        f"[主动对话-并发保护] 等待普通流程结束后重新判断未通过，"
                        f"跳过本轮主动对话：{recheck_reason}"
                    )
                    return
                if debug_mode:
                    logger.info(
                        f"[主动对话-并发保护] 等待普通流程结束后重新判断通过：{recheck_reason}"
                    )

            # ========== 步骤1: 构造系统提示词 ==========
            if cls._debug_mode:
                logger.info("[主动对话-步骤1] 构造系统提示词")

            # 构造详细的主动对话提示词（参考 reply_handler.py 的风格）
            default_proactive_prompt = """
你的任务：直接生成你要说的话。系统已经完成了"现在适不适合主动开口"的判断，你无需再考虑该不该说话。你只需根据上下文自然地发起话题：可以延续最近的讨论，可以回应未回复的消息，也可以开启全新话题。无论选择哪个方向，直接说出来就好，不要解释你的选择。

你已经有一段时间没有说话了。现在你可以主动发起一个新话题，或者针对之前的对话内容做一些自然的延伸。

🔍 **【上下文说明】** 🔍：
- 历史上下文已按时间顺序排列，包括你回复过的、以及其他人之间的对话
- 每条消息都用大括号 {{ }} 包裹以明确边界（{{ 独占一行表示消息开始，}} 独占一行表示消息结束），大括号内即为单条消息的完整内容。
- 标有 **【📦近期未回复】** 的条目是用户发送但你当时未予回复的消息，可作为了解近期话题的参考
- 如果有近期未回复消息，你可以选择自然地回应这些话题，或发起全新话题，取决于你的判断
- **真正读懂上下文，不要走马观花**：
  * 认真看清楚每条消息是谁说的、在聊什么、有没有未解答的问题或值得接的话头
  * 感受一下群里整体的氛围和情绪，再决定说什么
  * 不要只瞄一眼最后几条就随便凑一句话——先摸清楚背景再开口
- **主动话题的来源**（优先级从高到低）：
  * ✅ **最佳选择**：基于近期未回复消息延伸话题（如果有有价值的内容）
  * ✅ **次选**：基于更早的历史对话延伸话题
  * ✅ **可选**：发起完全新的话题（但最好与群氛围相关）

核心要求：
1. **话题要自然** - 不要生硬，就像是你自己突然想到了什么话题
2. **可以是问题、分享、或感想** - 展现你的个性和想法
3. **避免低质量开场** - 禁止"在吗"、"干嘛呢"、"有人吗"等无聊开场
4. **与上下文相关** - 最好与之前的聊天内容（特别是近期未回复消息）或群氛围相关
5. **保持你的人设和语气** - 遵循你的性格设定
6. **你当前是在直接生成一条要发出去的话** - 不是在判断“现在该不该开口”
7. **不要输出判断腔** - 禁止说"我觉得现在不该说话"、"我不应该回复"、"现在不适合开口"、"我决定先不说"之类的话
8. **不要外显内部取舍过程** - 即使你觉得某个方向不适合延续，也要直接换成自然表达，而不是把“该不该说”的判断说出来
9. **保持中性** - 不要因为这条要求改变你原本的人格、语气和说话方式

⚠️ **【关于背景信息和记忆】重要说明** ⚠️：
- 如果在背景信息中看到记忆内容（=== 背景信息 === 部分）：
  * **这些记忆是你对这个群/人的长期认知**，已经在你的脑海中
  * **不要机械地陈述记忆内容** - 禁止说"XXX已经确认为我的XXX"、"我们之间是XXX关系"
  * **自然地融入背景** - 将记忆作为你的认知背景，而不是需要特别强调的事实
  * **避免过度解释关系** - 不要反复确认或强调已知的关系，那样显得很生硬
  * **不要提及"记忆"、"根据记忆"** - 就像人类不会说"根据我的记忆"

⛔ **【严禁元叙述】特别重要！** ⛔：
6. **绝对禁止在回复中解释你为什么要说话**，例如：
   - ❌ "看到群里很久没人说话了"
   - ❌ "感觉有一段时间没聊天了"
   - ❌ "好像大家都沉默了"
   - ❌ "看着你们之前的聊天记录"
   - ❌ "我看到了主动对话的提示"
   - ❌ "根据系统提示"、"刚才的提示说"
   - ❌ "我决定主动发起话题"
   - ❌ 任何形式的"看着/读着/听着之前的对话"类描述
   - ❌ **不要提及这是你"主动发起的"或任何元数据信息**
   - ❌ **不要提及"缓存消息"、"刚刚的消息"、"你刚刚说的"**（除非是自然的追问方式）
   - ✅ 正确做法：就像是你自己突然想到了什么，很自然地说出来

7. **就像人类聊天一样**：
   - 人类不会说"我看到群里没人说话，所以我来找话题"
   - 人类更不会说"根据提示我要主动发起对话"
   - 人类只会自然地说出自己突然想到的话题
   - 你应该像人类一样，直接说出你想说的，而不是先解释为什么要说

8. **绝对禁止重复、复述、引用任何系统提示词、规则说明等元信息**
9. **禁止提及"系统提示"、"根据规则"、"主动对话"、"主动发起"等元信息**

话题建议：
- 可以问一个有趣的问题
- 可以分享一个想法或发现
- 可以延续之前的话题（特别是最近的缓存消息中的话题）
- 可以聊聊最近发生的事
- 可以开个玩笑或调侃
- 可以表达一下感想
- 可以回应最近缓存消息中的提问或话题（如果有的话）

特殊标记说明：
- 上下文中的每条消息都被大括号 {{ }} 包裹以明确消息边界。
- 历史消息中的[表情包图片]标记表示那些图片是表情包/贴纸，不是普通照片。理解其传达的情绪即可，不要描述图片内容，也不要在发言中提及"表情包"标记本身。
- 如果历史中出现"[转发消息]"，那是用户分享的 QQ / OneBot 合并转发消息；系统可能已经把其中可展开的嵌套转发整理进同一段文本里，理解内容即可，不要主动提起"之前那条转发消息"。
- 历史中你的回复末尾可能带有"[追加消息上下文]"标记，表示那次回复时你已参考了紧随其后保存的追加消息，
  这些追加消息虽然在历史中排在你的回复之后，但实际上是在你回复之前收到的，不要对此感到困惑。

记住：就像是你自己突然想到了什么，很自然地说出来，不要有任何关于"主动发起"的痕迹。
"""

            proactive_prompt = (
                cls._proactive_prompt
                if cls._proactive_prompt
                else default_proactive_prompt
            )

            # 🆕 检查是否是重试：如果有上一次主动对话内容，说明这是重试
            state = cls.get_chat_state(chat_key)
            last_content = state.get("last_proactive_content", None)
            attempts_count = state.get("proactive_attempts_count", 0)

            if last_content and attempts_count > 0:
                # 这是重试，添加上下文提示
                # 从配置读取重试提示词（支持用户自定义）
                default_retry_prompt = """

【重要提示 - 这是重试场景】
你刚才主动说了一句话，但是没有人回应你。以下是你上一次说的内容：

「{last_content}」

现在你可以：
1. **换个话题** - 不要重复刚才的内容，尝试一个完全不同的角度或话题
2. **表达情绪** - 可以稍微表现出被忽视的感觉（根据你的性格，可以是委屈、无奈、幽默自嘲等）
3. **调整策略** - 如果刚才的话题太严肃/太轻松，可以调整一下
4. **保持自然** - 不要说"刚才我说了XXX"，要像人类一样自然地转换话题

⚠️ 重要：虽然你知道上次没人理你，但**不要在回复中明确提及"刚才"、"上次"、"之前我说的"**等，
要表现得像是你自己自然地想到了新话题，或者用更委婉的方式表达（比如"算了"、"好吧"、"那换个话题"等）。
"""

                retry_prompt_template = (
                    cls._proactive_retry_prompt
                    if cls._proactive_retry_prompt
                    else default_retry_prompt
                )

                # 替换 {last_content} 占位符为实际内容
                retry_context = retry_prompt_template.format(last_content=last_content)

                proactive_prompt = retry_context + "\n" + proactive_prompt

                if debug_mode:
                    logger.info(
                        f"🔄 [主动对话-重试] 群{chat_key} - "
                        f"检测到重试（尝试{attempts_count}次），已注入上次内容提示"
                    )

            # 🔧 修复：检查吐槽系统（如果满足条件）
            complaint_info = cls.generate_complaint_prompt(chat_key, config)
            is_complaint_triggered = complaint_info.get("triggered", False)
            complaint_priority = complaint_info.get("priority", False)
            complaint_prompt_text = complaint_info.get("prompt", "")
            complaint_level = complaint_info.get("level", "none")

            # 🔧 修复：根据吐槽优先级决定提示词
            if is_complaint_triggered and complaint_priority:
                # 吐槽优先：只使用吐槽提示词，不使用普通主动对话提示词
                proactive_prompt = complaint_prompt_text
                logger.info(
                    f"🤐 [主动对话-吐槽触发] 群{chat_key} - "
                    f"累积失败{complaint_info.get('failure_count', 0)}次，"
                    f"触发{complaint_level}级吐槽，优先发送吐槽信息"
                )
            elif is_complaint_triggered and complaint_prompt_text:
                # 普通模式：附加吐槽提示词到主动对话提示词
                proactive_prompt += complaint_prompt_text
                logger.info(
                    f"💬 [主动对话-吐槽附加] 群{chat_key} - "
                    f"累积失败{complaint_info.get('failure_count', 0)}次，"
                    f"触发{complaint_level}级吐槽，附加到主动对话"
                )

            # 🔧 优化：根据是否是重试场景，使用不同的标记
            # 指令（proactive_prompt）将进入 system_prompt；
            # 标记（proactive_marker）留在 user prompt。
            proactive_marker = ""
            if cls._include_timestamp:
                try:
                    dt = datetime.now()
                    weekday_names = [
                        "周一",
                        "周二",
                        "周三",
                        "周四",
                        "周五",
                        "周六",
                        "周日",
                    ]
                    weekday = weekday_names[dt.weekday()]
                    current_time_str = dt.strftime(f"%Y-%m-%d {weekday} %H:%M:%S")
                    proactive_marker = f"[{current_time_str}] "
                except Exception as e:
                    logger.warning(f"[主动对话] 生成时间戳失败: {e}")

            if last_content and attempts_count > 0:
                proactive_marker += "[🔄再次尝试对话]"
            else:
                proactive_marker += "[🎯主动发起新话题]"

            proactive_marker = MessageCleaner.mark_proactive_chat_message(
                proactive_marker
            )

            # ========== 步骤1.5: 🆕 注入注意力用户信息（如果启用）==========

            if cls._enable_attention_mechanism and cls._proactive_use_attention:
                if debug_mode:
                    logger.info("[主动对话-步骤1.5] 注入注意力用户信息")

                try:
                    # 🆕 步骤1.5.1: 概率判断是否参考注意力排行榜

                    reference_probability = (
                        cls._proactive_attention_reference_probability
                    )
                    should_reference = random.random() < reference_probability

                    if debug_mode or cls._debug_mode:
                        logger.info(
                            f"[主动对话-注意力] 参考排行榜概率: {reference_probability:.2f}, "
                            f"本次{'参考' if should_reference else '不参考'}排行榜"
                        )

                    if not should_reference:
                        # 不参考排行榜，跳过注意力用户注入
                        if debug_mode or cls._debug_mode:
                            logger.info(
                                "[主动对话-注意力] 本次主动对话不参考注意力排行榜，"
                                "将进行随机话题"
                            )
                    else:
                        # 导入注意力管理器
                        from .attention_manager import AttentionManager

                        # 🆕 步骤1.5.2: 解析权重配置并获取候选用户
                        # 解析权重字符串配置

                        weight_str = cls._proactive_attention_rank_weights
                        rank_weights = cls.parse_rank_weights(weight_str)

                        # 根据权重配置数量决定候选池大小
                        # 例如配置了6个权重，就获取前6名用户
                        candidate_pool_size = len(rank_weights)

                        # 获取高注意力用户列表（数量由权重配置决定）
                        attention_platform_name = platform_name or platform_id
                        top_users = await AttentionManager.get_top_attention_users(
                            platform_name=attention_platform_name,
                            is_private=is_private,
                            chat_id=chat_id,
                            limit=candidate_pool_size,
                        )

                    if should_reference and top_users and len(top_users) > 0:
                        # 🆕 步骤1.5.3: 智能选择要关注的用户（基于权重）
                        state = cls.get_chat_state(chat_key)

                        # 获取最多选择数量

                        max_selected = cls._proactive_attention_max_selected_users

                        # 准备候选用户列表（取实际用户数和权重配置数的较小值）
                        candidates = top_users[: min(len(rank_weights), len(top_users))]

                        # 如果实际候选数小于权重配置数，只使用对应数量的权重
                        effective_weights = rank_weights[: len(candidates)]

                        if debug_mode or cls._debug_mode:
                            logger.info(
                                f"[主动对话-注意力] 候选池: {len(candidates)}个用户, "
                                f"权重分布: {', '.join([f'第{i + 1}名={w:.1%}' for i, w in enumerate(effective_weights)])}"
                            )

                        # 使用加权随机选择用户
                        selected_users = []
                        available_indices = list(range(len(candidates)))

                        # 根据权重进行加权随机选择
                        for _ in range(min(max_selected, len(candidates))):
                            if not available_indices:
                                break

                            # 获取当前可用候选的权重
                            current_weights = [
                                effective_weights[i] for i in available_indices
                            ]

                            # 加权随机选择（random.choices内部会自动归一化）
                            selected_idx = random.choices(
                                available_indices, weights=current_weights, k=1
                            )[0]

                            selected_users.append(
                                {
                                    "user": candidates[selected_idx],
                                    "rank": selected_idx + 1,
                                }
                            )

                            # 从可用列表中移除已选择的
                            available_indices.remove(selected_idx)

                        # 按排名排序选中的用户（第1名在前）
                        selected_users.sort(key=lambda x: x["rank"])

                        if debug_mode or cls._debug_mode:
                            selected_names = [
                                f"{s['user'].get('user_name', '未知')}(第{s['rank']}名)"
                                for s in selected_users
                            ]
                            logger.info(
                                f"[主动对话-注意力] 智能选择了 {len(selected_users)} 个用户: "
                                f"{', '.join(selected_names)}"
                            )

                        # 检查是否有上一次互动的用户记录
                        last_attention_user = state.get("last_attention_user_id", None)
                        last_attention_user_name = state.get(
                            "last_attention_user_name", None
                        )

                        # 判断是否要特别关注上一次的用户（概率控制）
                        focus_last_user = False

                        focus_probability = cls._proactive_focus_last_user_probability
                        if (
                            last_attention_user
                            and last_attention_user_name
                            and random.random() < focus_probability
                        ):
                            # 检查上次用户是否在本次选中的用户中
                            if any(
                                s["user"].get("user_id") == last_attention_user
                                for s in selected_users
                            ):
                                focus_last_user = True
                                if debug_mode or cls._debug_mode:
                                    logger.info(
                                        f"[主动对话-注意力] 概率命中({focus_probability:.2f})，"
                                        f"将特别关注上一次的用户: {last_attention_user_name}"
                                    )

                        # 记录当前最高注意力用户（用于下次参考）
                        # 注意：这里记录的是实际选中的最高排名用户
                        if selected_users and selected_users[0]["user"].get("user_id"):
                            state["last_attention_user_id"] = selected_users[0][
                                "user"
                            ].get("user_id")
                            state["last_attention_user_name"] = selected_users[0][
                                "user"
                            ].get("user_name", "未知")

                        # 🆕 步骤1.5.4: 构造智能化的注意力用户提示词
                        attention_info = "\n\n=== 💡 当前对话焦点 ===\n"
                        if len(selected_users) == 1:
                            attention_info += "你可以适当关注以下用户：\n\n"
                        else:
                            attention_info += (
                                "你可以适当关注以下用户（按注意力从高到低）：\n\n"
                            )

                        # 🔧 检查是否启用@转换，决定是否在提示词中展示用户ID
                        enable_at_conversion = cls._enable_proactive_at_conversion

                        # 构造选中用户的信息列表
                        for idx, selected in enumerate(selected_users, 1):
                            user = selected["user"]
                            user_name = user.get("user_name", "未知用户")
                            user_id = user.get("user_id", "")
                            attention_score = user.get("attention_score", 0.0)
                            emotion = user.get("emotion", 0.0)

                            # 判断是否是上一次关注的用户
                            is_last_user = (
                                focus_last_user and user_id == last_attention_user
                            )

                            # 构造情绪描述
                            if emotion > 0.6:
                                emotion_desc = "（情绪：非常积极✨）"
                            elif emotion > 0.3:
                                emotion_desc = "（情绪：较为积极😊）"
                            elif emotion > -0.3:
                                emotion_desc = "（情绪：中性😐）"
                            elif emotion > -0.6:
                                emotion_desc = "（情绪：有些消极😔）"
                            else:
                                emotion_desc = "（情绪：较为消极😞）"

                            # 构造用户ID显示（仅在启用@转换时展示）
                            id_display = (
                                f" (ID: {user_id})"
                                if enable_at_conversion and user_id
                                else ""
                            )

                            # 添加用户信息
                            prefix = f"{idx}. "
                            if is_last_user:
                                prefix = f"{idx}. ⭐ "
                                attention_info += (
                                    f"{prefix}**{user_name}**{id_display} "
                                    f"[注意力: {attention_score:.2f}] {emotion_desc}\n"
                                )
                                attention_info += (
                                    "   💬 提示：这是你上一次主要互动的对象，"
                                    "可以考虑延续之前的话题或关心ta的近况\n\n"
                                )
                            else:
                                attention_info += (
                                    f"{prefix}{user_name}{id_display} "
                                    f"[注意力: {attention_score:.2f}] {emotion_desc}\n"
                                )

                        attention_info += (
                            "\n💡 **使用建议**：\n"
                            "- 你可以根据上述用户的注意力和情绪，选择合适的话题方向\n"
                            "- 但这只是参考，不一定非要提到他们，也可以聊其他话题\n"
                            "- 如果选择关注这些用户，请自然地融入话题，不要显得刻意\n"
                            '- ⚠️ 重要：不要在回复中提及"注意力"、"情绪"、"排行榜"等元信息\n'
                        )

                        # 🆕 当启用@转换时，告诉AI可以使用[at:ID]格式
                        if enable_at_conversion:
                            attention_info += (
                                "- 💬 如果你想@某个用户，请使用 [at:用户ID] 格式"
                                "（如 [at:123456]），系统会自动转换为真实的@消息\n"
                            )

                        # 将注意力信息添加到提示词中
                        proactive_marker += attention_info

                        if debug_mode or cls._debug_mode:
                            logger.info(
                                f"[主动对话-注意力] 已智能选择并注入 {len(selected_users)} 个用户信息"
                            )
                            if focus_last_user:
                                logger.info(
                                    f"[主动对话-注意力] 特别标记了上一次互动用户: {last_attention_user_name}"
                                )
                    else:
                        if debug_mode or cls._debug_mode:
                            logger.info("[主动对话-注意力] 没有找到高注意力用户")

                except Exception as e:
                    logger.warning(
                        f"[主动对话-注意力] 注入注意力用户信息失败: {e}",
                        exc_info=True,
                    )

            # ========== 步骤2: 提取历史上下文（从官方对话系统提取，与主动回复逻辑一致）==========
            if debug_mode:
                logger.info("[主动对话-步骤2] 提取历史上下文（从官方对话系统）")

            max_context = cls._max_context_messages

            # 🔧 配置矫正：处理类型和异常值
            # 1. 首先确保是整数类型（配置文件可能传入字符串）
            if not isinstance(max_context, int):
                try:
                    max_context = int(max_context)
                    if debug_mode:
                        logger.info(
                            f"[主动对话-配置矫正] max_context_messages 从 {type(cls._max_context_messages).__name__} 转换为 int: {max_context}"
                        )
                except (ValueError, TypeError):
                    logger.warning(
                        f"⚠️ [主动对话-配置矫正] max_context_messages 配置值 '{cls._max_context_messages}' 无法转换为整数，已矫正为 -1（不限制）"
                    )
                    max_context = -1

            # 2. 处理异常值（小于 -1 的情况）
            if isinstance(max_context, int) and max_context < -1:
                logger.warning(
                    f"⚠️ [主动对话-配置矫正] max_context_messages 配置值 {max_context} 小于 -1，已矫正为 -1（不限制）"
                )
                max_context = -1

            if debug_mode:
                context_limit_desc = (
                    "不限制"
                    if max_context == -1
                    else "不获取历史"
                    if max_context == 0
                    else f"限制为 {max_context} 条"
                )
                logger.info(
                    f"[主动对话] 上下文限制: {max_context} ({context_limit_desc})"
                )

            history_messages = []
            storage_platform_name = platform_name or platform_id
            if not cls.is_group_enabled(chat_key):
                return
            route = cls._platform_meta[chat_key]
            if route["platform_id"] != platform_id:
                return
            self_id = route["self_id"]
            unified_msg_origin = route["origin"]
            target = ProactiveSession(
                platform_name, platform_id, raw_id(chat_id), self_id, unified_msg_origin
            )
            try:
                virtual_event = target.create_event(context)
            except Exception as exc:
                logger.warning(f"[主动对话] 无法确认原平台会话，跳过本次触发（{type(exc).__name__}）")
                return

            # 关键日志：显示构造的 unified_msg_origin，用于排查记忆获取问题
            logger.info(
                f"[主动对话] 构造会话标识:\n"
                f"  unified_msg_origin: {unified_msg_origin}\n"
                f"  platform_id: {platform_id}\n"
                f"  chat_id: {chat_id}\n"
                f"  is_private: {is_private}"
            )

            # 与普通回复共用历史读取、缓存去重、会话重置及开场预设过滤。
            # 机器人身份始终来自触发本次主动对话的实际平台实例，不能从旧消息推断。
            pending = getattr(plugin_instance, "pending_messages_cache", {}).get(chat_id, [])
            pending_snapshot = [
                item for item in cls.filter_expired_cached_messages(pending)
                if not (isinstance(item, dict) and item.get("window_buffered"))
            ]
            cached = ContextManager.cached_to_messages(
                pending_snapshot, storage_platform_name, is_private, chat_id, self_id
            )
            history_messages = await ContextManager.get_history_messages_by_params_with_fallback(
                platform_name=storage_platform_name,
                platform_id=platform_id,
                is_private=is_private,
                chat_id=chat_id,
                bot_id=self_id,
                max_messages=max_context,
                context=context,
                cached_messages=cached,
                unified_msg_origin=unified_msg_origin,
            )
            if debug_mode:
                logger.info(f"[主动对话] 获取历史 {len(history_messages)} 条")

            # 🔧 提前解析 bot 自身名称（避免后续多处重复调用 get_login_info）
            _resolved_self_name = await cls._resolve_self_name_from_platform(context, platform_id, self_id)

            # ── 身份提示：构建主动对话AI身份信息（预判断 + 生成共用） ──
            _proactive_id_block = ""
            if cls._enable_identity_prompt:
                _id_targets = cls._identity_prompt_ai_targets
                _inc_group = cls._identity_prompt_include_group_info
                _self_name_p = _resolved_self_name
                _self_id_p = str(self_id or "")
                _gname_p = None
                _gid_p = raw_id(chat_id)
                if _inc_group:
                    # 从 message_obj.group 获取群名（如果可用）
                    try:
                        if plugin_instance and hasattr(plugin_instance, "_cached_group_names"):
                            _cached = getattr(plugin_instance, "_cached_group_names", {})
                            _gname_p = _cached.get(chat_key) or None
                    except Exception:
                        pass
                # 🆕 解析 bot 自身的群角色（主动对话，无 event 时依赖缓存）
                _proactive_role = ""
                if cls._enable_group_role_display:
                    try:
                        if _gid_p and _self_id_p:
                            _proactive_role = await GroupRoleResolver.resolve_role(
                                None, _gid_p, _self_id_p
                            )
                    except Exception:
                        pass
                    if not _proactive_role:
                        _proactive_role = "身份解析失败"
                _proactive_id_block = IdentityPromptBuilder.build(
                    self_name=_self_name_p,
                    self_id=_self_id_p,
                    group_name=_gname_p,
                    group_id=_gid_p,
                    include_group_info=_inc_group,
                    group_role=_proactive_role,  # 🆕
                    log_prefix="[主动对话-身份提示]",
                )
                # 预判断AI是否收到身份提示
                _prejudge_gets_id = cls._enable_identity_prompt and _id_targets in (
                    "proactive_judge_only", "decision_and_proactive", "reply_and_proactive", "all_four"
                )
                # 生成AI是否收到身份提示
                _gen_gets_id = cls._enable_identity_prompt and _id_targets in (
                    "proactive_gen_only", "decision_and_proactive", "reply_and_proactive", "all_four"
                )

            formatted_context = await ContextManager.format_context_for_ai(
                history_messages,
                proactive_marker,
                self_id or "",
                include_timestamp=cls._include_timestamp,
                include_sender_info=cls._include_sender_info,
            )

            if debug_mode:
                logger.info(f"[主动对话] 格式化后长度: {len(formatted_context)} 字符")

            # ========== 步骤4: 注入记忆、工具、情绪 ==========
            final_message = formatted_context

            # 注入记忆

            if cls._enable_memory_injection:
                if debug_mode:
                    logger.info("[主动对话-步骤4.1] 注入记忆内容")

                # 获取记忆插件配置

                memory_mode = cls._memory_plugin_mode
                livingmemory_top_k = cls._livingmemory_top_k
                livingmemory_version = cls._livingmemory_version
                livingmemory_persona_compat_mode = cls._livingmemory_persona_compat_mode

                # auto模式：自动检测可用的记忆插件
                memory_mode, livingmemory_version = MemoryInjector.resolve_mode(
                    context, memory_mode, livingmemory_version
                )

                # 使用新的 get_memories_by_session 方法获取记忆（无需 event 对象）
                if memory_mode is None:
                    if debug_mode:
                        logger.info(
                            "[主动对话] auto模式未检测到可用的记忆插件，跳过记忆注入"
                        )
                elif MemoryInjector.check_memory_plugin_available(
                    context, mode=memory_mode, version=livingmemory_version
                ):
                    try:
                        memories = await MemoryInjector.get_memories_by_session(
                            context,
                            unified_msg_origin,
                            mode=memory_mode,
                            top_k=livingmemory_top_k,
                            version=livingmemory_version,
                            persona_compat_mode=livingmemory_persona_compat_mode,
                        )
                        if memories:
                            old_len = len(final_message)
                            final_message = MemoryInjector.inject_memories_to_message(
                                final_message, memories
                            )
                            if debug_mode:
                                logger.info(
                                    f"[主动对话] 已注入记忆内容({memory_mode}模式)，长度增加: {len(final_message) - old_len} 字符"
                                )
                        else:
                            if debug_mode:
                                logger.info("[主动对话] 未获取到记忆内容")
                    except Exception as e:
                        logger.warning(f"[主动对话] 注入记忆失败: {e}", exc_info=True)
                else:
                    if debug_mode:
                        logger.info(
                            f"[主动对话] 记忆插件({memory_mode}模式)不可用，跳过记忆注入"
                        )

            # ========== 步骤4.5: 🆕 主动对话AI预判断（可选）==========
            if cls._enable_proactive_ai_judge:
                if debug_mode:
                    logger.info("[主动对话-步骤4.5] AI预判断：是否适合发起主动对话")

                try:
                    # 保存原始完整提示词（判断完成后直接用于生成，不经过判断AI的提示词污染）
                    saved_final_message = final_message

                    from .decision_ai import DecisionAI

                    protocol_builder = DecisionAI

                    persona_result = await protocol_builder.resolve_judgment_persona(
                        context=context,
                        unified_msg_origin=unified_msg_origin,
                        include_persona=cls._proactive_ai_judge_include_persona,
                        configured_persona_name=cls._proactive_ai_judge_persona_name,
                        log_prefix="[主动对话-AI预判断]",
                    )
                    judge_persona_prompt = persona_result.get("system_prompt", "") or ""

                    default_judge_prompt = (
                        "你当前的任务是做‘是否适合主动开口’的判断，不是直接生成最终要发出去的话。\n\n"
                        + protocol_builder.build_judgment_persona_notice(
                            "主动对话预判断"
                        )
                        + "\n"
                        + "【主动对话预判断条件说明】\n"
                        + "- 你主要根据当前对话上下文、最近是否有人接话、距离你上次发言的间隔、当前时间段和整体氛围来判断。\n"
                        + "- 这里不是关键词直接唤起型流程；即使某些上下文里出现触发词，也不代表你必须主动开口。\n"
                        + "- 你的职责是判断‘现在这个时机是否适合主动发起一条新消息’，而不是设计回复内容本身。\n\n"
                        + "你的任务是根据以下对话上下文，判断当前是否适合以你的人格身份主动发起一条新消息。\n\n"
                        "判断标准：\n"
                        "1. 对话氛围是否适合你插入新话题（如果大家正在热聊某个与你无关的话题，可能不适合打断）\n"
                        "2. 是否有你可以自然接入的话题点或未回应的内容\n"
                        "3. 距离你上次发言是否已经过了合理的时间间隔\n"
                        "4. 当前时间段是否适合主动发言（深夜可能不太合适）\n"
                        "5. 结合你的人格特点，判断你这个角色在当前情境下是否会主动说话\n\n"
                        "历史标记说明：\n"
                        "- 上下文中的每条消息都用大括号 { } 包裹以明确消息边界。\n"
                        '- 历史中你的回复末尾可能带有"[追加消息上下文]"标记，表示那次回复时你已参考了紧随其后保存的追加消息，\n'
                        "  这些追加消息虽然在历史中排在你的回复之后，但实际上是在你回复之前收到的，不要对此感到困惑\n\n"
                        "【默认输出要求】：\n"
                        "- 适合现在主动发起对话：输出 yes\n"
                        "- 现在不适合，跳过这次：输出 no\n"
                        "- 默认情况下只需回答 yes 或 no，不要解释原因\n"
                        "- 如果系统通过【额外推理协议】要求先输出推理过程，则必须先输出推理块\n"
                        "- 推理块结束后，最后一行必须且只能是 yes 或 no\n"
                        "- 最终结论不得附带解释、标点或前后缀。"
                    )

                    # 根据是否启用额外推理，附加不同的输出协议
                    _use_reasoning = cls._enable_proactive_ai_reasoning
                    _r_start = (
                        cls._judgment_reasoning_start_marker if _use_reasoning else ""
                    )
                    _r_end = (
                        cls._judgment_reasoning_end_marker if _use_reasoning else ""
                    )

                    if _use_reasoning and _r_start and _r_end:
                        default_judge_prompt += (
                            protocol_builder._build_reasoning_protocol(
                                _r_start,
                                _r_end,
                                allowed_answers=["yes", "no"],
                            )
                        )
                    else:
                        default_judge_prompt += (
                            "请只回答 yes 或 no：\n"
                            "- yes = 适合现在主动发起对话\n"
                            "- no = 现在不适合，跳过这次\n\n"
                            "只需回答 yes 或 no，不要解释原因。"
                        )

                    judge_prompt_text = (
                        cls._proactive_ai_judge_prompt.strip()
                        if cls._proactive_ai_judge_prompt
                        else ""
                    )
                    # 稳妥兼容：开启额外推理时，保留用户提示词本体，仅在缺少推理协议时自动补充。
                    judge_prompt_text, _protocol_injected = (
                        protocol_builder._ensure_reasoning_protocol(
                            judge_prompt_text,
                            enable_reasoning=_use_reasoning,
                            reasoning_start_marker=_r_start,
                            reasoning_end_marker=_r_end,
                            allowed_answers=["yes", "no"],
                        )
                    )
                    if _protocol_injected and debug_mode:
                        logger.info(
                            "[主动对话-AI预判断] 已保留用户自定义提示词，并自动补充额外推理协议"
                        )
                    if not judge_prompt_text:
                        judge_prompt_text = default_judge_prompt

                    # 拼接：静态判断提示词 + 动态上下文（缓存友好：静态在前）
                    judge_full_prompt = (
                        judge_prompt_text
                        + "\n\n=== 以下是当前对话上下文 ===\n"
                        + saved_final_message
                    )

                    # 构建中性的系统提示词（不偏离人格判断）
                    judge_system_prompt = ""
                    if judge_persona_prompt:
                        judge_system_prompt = (
                            "你当前扮演的人格设定如下，请以此人格的视角进行判断：\n\n"
                            + judge_persona_prompt
                        )
                    if _proactive_id_block and _prejudge_gets_id:
                        judge_system_prompt += _proactive_id_block

                    # 调用AI判断（支持备用提供商：超时/报错/空响应自动换下一个）
                    judge_timeout = cls._proactive_ai_judge_timeout

                    async def _attempt_judge(provider):
                        resp = await provider.text_chat(
                            prompt=judge_full_prompt,
                            contexts=[],
                            image_urls=[],
                            func_tool=None,
                            system_prompt=judge_system_prompt,
                            session_id=unified_msg_origin,
                        )
                        return resp.completion_text

                    judge_response, _used_provider, _ai_errored = await call_ai_with_fallback(
                        context,
                        cls._decision_ai_provider_id,
                        cls._decision_ai_fallback_provider_ids,
                        _attempt_judge,
                        timeout=judge_timeout,
                        label="主动对话-AI预判断",
                        umo=unified_msg_origin,
                    )

                    if not judge_response:
                        if _ai_errored:
                            logger.info(
                                "[主动对话-AI预判断] 超时跳过，不影响打分/概率/冷淡期/沉默计时器机制，快速进入下一次"
                            )
                        return

                    # 🆕 统一解析协议：支持额外推理块提取
                    from .ai_response_filter import AIResponseFilter

                    _use_reasoning = cls._enable_proactive_ai_reasoning
                    _r_start = (
                        cls._judgment_reasoning_start_marker if _use_reasoning else ""
                    )
                    _r_end = (
                        cls._judgment_reasoning_end_marker if _use_reasoning else ""
                    )

                    parse_result = AIResponseFilter.parse_decision_response(
                        judge_response,
                        start_marker=_r_start,
                        end_marker=_r_end,
                    )

                    # 如果启用了额外推理且开启了日志，按配置输出推理信息
                    if _use_reasoning:
                        protocol_builder.log_reasoning_output(
                            log_prefix="[主动对话-AI预判断-额外推理]",
                            raw_response=judge_response,
                            parse_result=parse_result,
                            log_enabled=cls._proactive_ai_reasoning_log,
                            log_mode=cls._proactive_ai_reasoning_log_mode,
                        )

                    judge_answer = (
                        (parse_result.get("normalized_answer") or "").strip().lower()
                    )
                    judge_pass = judge_answer in (
                        "yes",
                        "y",
                        "是",
                        "应该",
                        "回复",
                        "适合",
                    )

                    if debug_mode:
                        logger.info(
                            f"[主动对话-AI预判断] AI原始回复: {judge_response[:100]}, "
                            f"解析结果: {'通过' if judge_pass else '不通过'}"
                        )

                    if not judge_pass:
                        # AI判断不通过 → 不触发冷却，重置计时器（与未通过概率筛选一致）
                        logger.info(
                            f"[主动对话-AI预判断] 群{chat_key} - AI判断当前不适合主动对话，跳过本次触发"
                        )
                        state = cls.get_chat_state(chat_key)
                        state["last_bot_reply_time"] = time.time()
                        return

                    logger.info(
                        f"[主动对话-AI预判断] 群{chat_key} - AI判断通过，继续生成主动对话"
                    )
                    # 恢复原始提示词（判断AI的提示词不传递给生成AI）
                    final_message = saved_final_message

                except Exception as e:
                    logger.error(
                        f"[主动对话-AI预判断] 群{chat_key} - {format_ai_error(e, '主动对话预判断')}"
                    )
                    logger.info(
                        "[主动对话-AI预判断] AI调用失败，跳过本次主动对话（不影响打分/概率/冷淡期/沉默计时器机制）"
                    )
                    return

            # 更新情绪状态（如果启用，放在AI预判断之后避免影响判断）。
            # 情绪提示改为在 on_llm_request 中追加到 system_prompt。
            _proactive_mood_hint = None
            if (
                hasattr(plugin_instance, "mood_enabled")
                and plugin_instance.mood_enabled
                and hasattr(plugin_instance, "mood_tracker")
                and plugin_instance.mood_tracker
            ):
                if debug_mode:
                    logger.info("[主动对话-步骤4.6] 更新情绪状态")

                plugin_instance.mood_tracker.update_mood_from_context(
                    chat_id, formatted_context
                )
                current_mood = plugin_instance.mood_tracker.get_current_mood(chat_id)
                if current_mood != "平静":
                    _proactive_mood_hint = (
                        f"[系统信息-情绪参考: {current_mood}"
                        "（在你的人格基调上自然体现，不要偏离人格设定）]"
                    )

            # ========== 步骤5: 调用AI生成回复 ==========
            if debug_mode:
                logger.info("[主动对话-步骤5] 调用AI生成回复")
                logger.info(f"[主动对话] 最终消息长度: {len(final_message)} 字符")

            # 🔧 修复：直接使用 persona_manager 获取最新人格配置，支持多会话和实时更新
            system_prompt = ""
            begin_dialogs_text = ""
            try:
                _, default_persona = await session_persona(
                    context, unified_msg_origin, platform_name
                )

                system_prompt = default_persona.get("prompt", "")

                # 获取begin_dialogs并转换为文本
                begin_dialogs = default_persona.get("_begin_dialogs_processed", [])
                if begin_dialogs:
                    # 将begin_dialogs转换为文本格式，并入prompt
                    dialog_parts = []
                    for dialog in begin_dialogs:
                        role = dialog.get("role", "user")
                        content = dialog.get("content", "")
                        if role == "user":
                            dialog_parts.append(f"用户: {content}")
                        elif role == "assistant":
                            dialog_parts.append(f"AI: {content}")
                    if dialog_parts:
                        begin_dialogs_text = (
                            "\n=== 预设对话 ===\n" + "\n".join(dialog_parts) + "\n\n"
                        )

                if debug_mode:
                    logger.info(
                        f"✅ [主动对话-人格获取] 已获取当前人格配置，人格名: {default_persona.get('name', 'default')}, 长度: {len(system_prompt)} 字符"
                    )
                    if begin_dialogs_text:
                        logger.info(
                            f"[主动对话-人格获取] 已获取begin_dialogs并转换为文本，长度: {len(begin_dialogs_text)} 字符"
                        )
            except Exception as e:
                logger.warning(f"[主动对话-人格获取] 获取失败: {e}，使用空人格")

            # 固定示例和人格在同一个前缀中，保持本轮历史在用户内容位置。
            if begin_dialogs_text:
                system_prompt += begin_dialogs_text
            logger.info("✨ [主动对话生成] 正在调用AI生成主动话题...")

            # 🆕 v1.2.0: 创建 ProviderRequest 并尝试触发 on_llm_request 钩子
            # 这样可以让其他插件（如 emotionai）注入提示词
            # 主动对话不需要工具调用：保留 on_llm_request 钩子用于其他插件注入提示词，
            # 但显式不向模型传递工具集，避免无意义的工具调用与额外 token 开销。
            req = ProviderRequest(
                prompt="",
                session_id=unified_msg_origin,
                image_urls=[],
                func_tool=None,
                contexts=[],
                system_prompt=system_prompt,
                conversation=None,
            )

            try:
                from astrbot.core.pipeline.context_utils import call_event_hook

                # 设置标记，让 main.py 的 on_llm_request 钩子能识别
                virtual_event.set_extra(PLUGIN_REQUEST_MARKER, True)
                virtual_event.set_extra(PLUGIN_CUSTOM_CONTEXTS, [])
                virtual_event.set_extra(PLUGIN_CUSTOM_SYSTEM_PROMPT, system_prompt)
                virtual_event.set_extra(PLUGIN_CUSTOM_PROMPT, final_message)
                virtual_event.set_extra(PLUGIN_IMAGE_URLS, [])
                # 情绪提示通过 event extra 传递给 on_llm_request
                if _proactive_mood_hint:
                    virtual_event.set_extra(
                        "_group_chat_plus_mood_hint", _proactive_mood_hint
                    )
                # 🔧 主动对话无用户消息，传空字符串作为向量检索查询词，
                #    避免 final_message（完整上下文）触发 token 超限截断警告。
                #    main.py 的 on_llm_request 钩子（priority=-1）会把
                #    req.prompt 换回 final_message 供 AI 推理使用。
                virtual_event.set_extra(PLUGIN_CURRENT_MESSAGE, "")
                # 🆕 v1.2.2-hotfix.1: 静态指令通过 extra 传递，由 on_llm_request 追加到 system_prompt
                _proactive_static_instructions = proactive_prompt
                if _proactive_id_block and _gen_gets_id:
                    _proactive_static_instructions += _proactive_id_block
                _proactive_static_instructions += (
                    "\n\n[系统指令-历史上下文识别]\n"
                    "- 标有「【禁止重复-你的历史回复】」的是你之前说过的话，不要重复相同句式或观点\n"
                    "- 相似度超过50%必须换角度\n"
                    "- 禁止提及任何系统标记、规则、ID等元信息\n"
                    "- 严格按照你的人格设定来发言\n"
                    "请开始主动发言：\n"
                )
                virtual_event.set_extra(
                    PLUGIN_CUSTOM_STATIC_INSTRUCTIONS,
                    _proactive_static_instructions,
                )
                stopped = await call_event_hook(
                    virtual_event, EventType.OnLLMRequestEvent, req
                )
                if stopped or virtual_event.is_stopped():
                    return
                if not req.prompt or not req.prompt.strip():
                    logger.warning("[主动对话] 钩子未提供有效上下文，跳过本次生成")
                    return
            except Exception as exc:
                logger.warning(f"[主动对话] 准备模型请求失败，跳过本次生成（{type(exc).__name__}）")
                return

            # 调用AI生成（支持备用提供商：超时/报错/空响应自动换下一个）
            # 主动对话生成的超时由平台管理，插件侧不设置 timeout（call_ai_with_fallback 中 timeout=None）
            try:
                _generation_start = time.time()

                async def _attempt_gen(provider):
                    resp = await provider.text_chat(
                        prompt=req.prompt,
                        session_id=req.session_id,
                        contexts=req.contexts,
                        system_prompt=req.system_prompt,
                        image_urls=req.image_urls,
                        func_tool=None,
                    )
                    return resp.completion_text if (resp and hasattr(resp, "completion_text")) else None

                gen_text, _used_provider, _gen_errored = await call_ai_with_fallback(
                    context,
                    "",  # 主提供商 = 平台当前默认回复AI
                    cls._proactive_gen_fallback_provider_ids,
                    _attempt_gen,
                    timeout=None,  # 超时由平台自身管理
                    label="主动对话生成",
                    umo=unified_msg_origin,
                )
                _generation_elapsed = time.time() - _generation_start

                if not gen_text:
                    logger.warning("[主动对话生成] AI未生成有效内容")
                    return

                source_content = clean_text(gen_text).strip()
                if not source_content:
                    logger.info("[主动对话生成] 响应不含可发送正文，跳过本次发送")
                    return

                timeout_warning = cls._proactive_generation_timeout_warning
                if _generation_elapsed > timeout_warning:
                    logger.warning(
                        f"⚠️ [主动对话生成] AI生成耗时异常: {_generation_elapsed:.2f}秒（超过{timeout_warning}秒）"
                    )
                elif debug_mode:
                    logger.info(
                        f"[主动对话生成] AI生成耗时: {_generation_elapsed:.2f}秒"
                    )

                logger.info(
                    f"✅ [主动对话生成] AI成功生成内容，长度: {len(source_content)} 字符"
                )
            except Exception as e:
                logger.error(f"{format_ai_error(e, '主动对话生成')}")
                logger.info(
                    "[主动对话] AI调用失败，跳过本次主动对话（不影响打分/概率/冷淡期机制）"
                )
                return

            # ========== 🆕 v1.2.0: 应用输出内容过滤（独立于保存过滤，与普通回复流程一致）==========
            # 输出过滤：控制发送给用户的内容
            output_content = source_content
            try:
                if cls._content_filter:
                    output_content = cls._content_filter.process_for_output(source_content)
                elif (
                    cls._enable_output_content_filter
                    and cls._output_content_filter_rules
                ):
                    # 冗余设计：如果没有共享过滤器实例，使用静态方法直接过滤
                    from .content_filter import ContentFilter

                    output_content = ContentFilter.filter_for_output(
                        source_content,
                        cls._enable_output_content_filter,
                        cls._output_content_filter_rules,
                    )
            except Exception as e:
                logger.error(
                    f"[主动对话-输出过滤] 过滤异常，跳过本次发送（{type(e).__name__}）"
                )
                return

            if output_content != source_content:
                logger.info(
                    f"[主动对话-输出过滤] 已过滤AI回复，原长度: {len(source_content)}, 过滤后: {len(output_content)}"
                )

            if not output_content.strip():
                logger.info("[主动对话-输出过滤] 过滤后内容为空，跳过发送")
                return

            # 去重使用输出过滤后的正文，错字和 @ 转换只改变实际发送的消息。
            send_content = output_content

            # ========== 步骤5.6: 🔄 重复消息检测（必须在错字模拟之前）==========
            # 检查生成的内容是否与最近发送的消息重复
            # 重复拦截意味着本次没有真实发言：不能保存主动提示/AI回复、
            # 不能把缓存转正，也不能记录主动成功或临时概率提升。
            # finally 仍会释放主动流程锁，让后续普通回复/冷群转正继续运行。
            is_duplicate_blocked = False
            if cls.check_duplicate_message(chat_key, output_content):
                logger.warning(
                    f"🚫 [主动对话] 群{chat_key} - 检测到重复消息，已跳过本次主动对话"
                    "（不发送、不保存、不转正缓存、不记录主动成功）"
                )
                is_duplicate_blocked = True
                return

            # ========== 步骤5.7: 🆕 应用错字模拟（在重复检测之后，装饰性修改）==========
            try:
                if (
                    hasattr(plugin_instance, "typo_enabled")
                    and plugin_instance.typo_enabled
                ):
                    if (
                        hasattr(plugin_instance, "typo_generator")
                        and plugin_instance.typo_generator
                    ):
                        processed_content = (
                            plugin_instance.typo_generator.process_reply(
                                send_content
                            )
                        )
                        if processed_content != send_content:
                            if debug_mode:
                                logger.info(
                                    f"[主动对话-错字模拟] 已添加错字，原长度: {len(send_content)}, "
                                    f"处理后: {len(processed_content)}"
                                )
                            send_content = processed_content  # 更新发送的内容
            except Exception as e:
                logger.error(f"[主动对话-错字模拟] 处理时发生异常: {e}", exc_info=True)

            # ========== 步骤5.8: 🆕 应用延迟模拟（基于实际输出正文）==========
            try:
                if (
                    hasattr(plugin_instance, "typing_simulator_enabled")
                    and plugin_instance.typing_simulator_enabled
                ):
                    if (
                        hasattr(plugin_instance, "typing_simulator")
                        and plugin_instance.typing_simulator
                    ):
                        if debug_mode:
                            logger.info("[主动对话-延迟模拟] 开始模拟打字延迟")

                        _typing_start = time.time()
                        # 延迟基于原始内容长度计算
                        await plugin_instance.typing_simulator.simulate_if_needed(
                            output_content
                        )
                        _typing_elapsed = time.time() - _typing_start

                        if debug_mode:
                            logger.info(
                                f"[主动对话-延迟模拟] 延迟完成，耗时: {_typing_elapsed:.2f}秒"
                            )
                        elif _typing_elapsed > 10:  # 超过10秒警告
                            logger.warning(
                                f"⚠️ [主动对话-延迟模拟] 延迟耗时异常: {_typing_elapsed:.2f}秒（超过10秒）"
                            )
            except Exception as e:
                logger.error(f"[主动对话-延迟模拟] 处理时发生异常: {e}", exc_info=True)

            # ========== 步骤6: 发送回复 ==========
            # 🔧 如果是重复消息，跳过发送但继续后续流程
            used_platform = platform_id  # 默认使用原始platform_id

            if not is_duplicate_blocked:
                if debug_mode:
                    logger.info("[主动对话-步骤6] 发送回复")

                try:
                    # 🆕 v1.2.0: 检查是否启用 @ 转换功能
                    enable_at_conversion = cls._enable_proactive_at_conversion

                    if enable_at_conversion:
                        # 查找平台类型名（meta.name），用于辅助 @ 转换的平台检测
                        platform_name_for_at = ""
                        try:
                            if hasattr(context, "platform_manager") and hasattr(
                                context.platform_manager, "platform_insts"
                            ):
                                for p_inst in context.platform_manager.platform_insts:
                                    if (
                                        hasattr(p_inst, "meta")
                                        and p_inst.meta().id == platform_id
                                    ):
                                        platform_name_for_at = p_inst.meta().name
                                        break
                        except Exception:
                            pass
                        # 尝试将 [at:QQ号] 标签转换为真实的 At 组件
                        at_converted, message_chain = cls.convert_at_tags_to_components(
                            send_content,
                            platform_id,
                            debug_mode,
                            platform_name_for_at,
                        )
                        if at_converted and debug_mode:
                            logger.info(
                                "[主动对话-@转换] 已将 @ 标签转换为真实 At 组件"
                            )
                    else:
                        # 未启用 @ 转换，直接使用纯文本消息链
                        message_chain = MessageChain().message(send_content)
                except Exception as e:
                    logger.error(
                        f"[主动对话发送] 群{chat_key} - 构造消息链失败: {e}",
                        exc_info=True,
                    )
                    # 🆕 v1.2.0: 如果转换失败，尝试使用原始文本消息链
                    try:
                        message_chain = MessageChain().message(send_content)
                        logger.info("[主动对话发送] 已回退到纯文本消息链")
                    except Exception as fallback_e:
                        logger.error(
                            f"[主动对话发送] 群{chat_key} - 回退构造消息链也失败: {fallback_e}",
                            exc_info=True,
                        )
                        return

                # 同群的另一个实例不一定拥有发送权限。投递失败时不得跨号重发。
                if not cls.is_group_enabled(chat_key):
                    return
                current = cls._platform_meta[chat_key]
                if current["origin"] != unified_msg_origin or current["self_id"] != self_id:
                    return
                try:
                    success = await target.send(context, message_chain)
                except Exception as send_error:
                    logger.warning(f"[主动对话] 原实例投递失败，保留缓存 ({type(send_error).__name__})")
                    return
                if not success:
                    logger.warning("[主动对话] 原实例未确认发送，跳过保存")
                    return

                cls.record_proactive_reply(chat_key, output_content)
            else:
                # 重复消息被拦截，跳过发送但记录日志
                if debug_mode:
                    logger.info(
                        "[主动对话-步骤6] 跳过发送（重复消息已拦截），继续后续流程"
                    )

            # ========== 步骤7: 保存历史（使用官方对话系统，与主动回复逻辑一致）==========
            # 🔧 如果是重复消息被拦截，跳过保存AI消息，但用户消息/提示词仍然保存
            if debug_mode:
                if is_duplicate_blocked:
                    logger.info(
                        "[主动对话-步骤7] 保存历史（重复消息已拦截，将跳过AI消息保存）"
                    )
                else:
                    logger.info("[主动对话-步骤7] 保存历史到官方对话系统")

            # 导入MessageCleaner用于清理消息
            from .message_cleaner import MessageCleaner

            # 构造unified_msg_origin（与主动回复逻辑一致）
            # 继续沿用收件时的会话和实例，不能根据群号重建路由。
            used_storage_platform_name = storage_platform_name
            if debug_mode:
                logger.info(f"[主动对话保存] unified_msg_origin: {unified_msg_origin}")

            # ⚠️ 【重要】保存的内容不包含记忆信息
            # 这里保存的是 proactive_marker + proactive_prompt（等价于旧版 proactive_system_prompt）
            # 而不是注入了记忆的 final_message（步骤4-5使用的）
            # 这样可以避免记忆内容污染官方对话历史，防止AI根据上下文反向污染记忆库

            # 新版本把标记和指令拆开了，这里拼回旧版 proactive_system_prompt 的格式
            # proactive_marker 已是 mark_proactive_chat_message 编码后的结果
            combined_prompt = proactive_marker + "\n" + proactive_prompt

            # 清理系统提示词，但保留主动对话标记（让AI能理解这是主动发起的对话）
            # 系统提示词格式: "PROACTIVE_CHAT_MARKER\n[🎯主动发起新话题]\n{实际提示内容}"
            # 使用 clean_message_preserve_proactive 保留主动对话标记，但清理其他系统提示词
            user_message = MessageCleaner.clean_message_preserve_proactive(
                combined_prompt
            )
            if not user_message:
                # 如果清理后为空，使用拼接后的提示词
                user_message = combined_prompt.strip()

            # 确保记忆内容没有被意外混入
            # user_message 应该只包含主动对话标记和基础提示，不包含 "=== 背景信息 ===" 部分
            if "=== 背景信息 ===" in user_message:
                logger.warning("[主动对话保存] 检测到记忆内容意外混入，正在清理...")
                # 移除记忆部分
                user_message = user_message.split("=== 背景信息 ===")[0].strip()

            # 输出和保存各自从模型正文开始，保存规则不能依赖展示结果。
            filtered_history = source_content
            try:
                if cls._content_filter:
                    filtered_history = cls._content_filter.process_for_save(source_content)
                elif cls._enable_save_content_filter and cls._save_content_filter_rules:
                    # 冗余设计：如果没有共享过滤器实例，使用静态方法直接过滤
                    from .content_filter import ContentFilter

                    filtered_history = ContentFilter.filter_for_save(
                        source_content,
                        cls._enable_save_content_filter,
                        cls._save_content_filter_rules,
                    )
            except Exception as e:
                logger.error(
                    f"[主动对话-保存过滤] 过滤异常，跳过本条 AI 历史（{type(e).__name__}）"
                )
                filtered_history = ""

            if filtered_history != source_content:
                logger.info(
                    f"[主动对话-保存过滤] 已过滤AI回复，原长度: {len(source_content)}, 过滤后: {len(filtered_history)}"
                )
            # 清理系统提示时只允许回退到过滤后的文本，不能恢复已删除的内容。
            bot_message = (
                MessageCleaner.clean_message(filtered_history) or filtered_history.strip()
            )

            # 重试内容会进入下次提示并落盘，复用无身份前缀的保存结果。
            state["last_proactive_content"] = bot_message or None

            if debug_mode:
                logger.info(
                    f"[主动对话保存] 提示词长度: {len(user_message)}，AI 回复长度: {len(bot_message)}"
                )

            # 获取conversation_manager
            cm = context.conversation_manager
            if not cm:
                logger.error("[主动对话保存] 无法获取conversation_manager")
                return

            # 使用实际发送成功的平台实例ID保存官方会话，避免无 event 场景误取其他实例。
            platform_id = used_platform

            # 获取当前对话ID，如果没有则创建
            curr_cid = await cm.get_curr_conversation_id(unified_msg_origin)

            if not curr_cid:
                if debug_mode:
                    logger.info(
                        f"[主动对话保存] 会话 {unified_msg_origin} 没有对话，创建新对话"
                    )

                # 创建对话标题
                title = f"群聊 {raw_id(chat_id)}" if not is_private else f"私聊 {chat_id}"

                try:
                    curr_cid = await cm.new_conversation(
                        unified_msg_origin=unified_msg_origin,
                        platform_id=platform_id,
                        title=title,
                        content=[],
                    )
                    if debug_mode:
                        logger.info(f"[主动对话保存] 成功创建新对话，ID: {curr_cid}")
                except Exception as create_err:
                    logger.error(
                        f"[主动对话保存] 创建对话失败: {create_err}",
                        exc_info=True,
                    )
                    return

            if not curr_cid:
                logger.error("[主动对话保存] 无法创建或获取对话ID")
                return

            # 获取当前对话的历史记录
            # 重要说明：
            # 1. 保存时不受 max_context_messages 配置限制，会保存完整的历史记录
            #    （max_context_messages 只用于限制发送给AI的上下文，不影响保存）
            # 2. 🔧 修复：主动对话完成后，需要将缓存消息转正保存，然后清空缓存
            #    这与普通对话流程保持一致，避免重复消息问题
            history_list = []
            try:
                conversation = await cm.get_conversation(
                    unified_msg_origin=unified_msg_origin, conversation_id=curr_cid
                )
                history_list = history_record.read_history(conversation, unified_msg_origin)
            except Exception as get_err:
                logger.error(f"[主动对话保存] 获取对话失败，保留原历史: {get_err}")
                return

            # ========== 🔧 修复：缓存消息转正保存（与普通流程一致）==========
            # 获取待转正的缓存消息
            cached_messages_to_convert = []
            cached_messages_raw = []
            for_save = []
            cached_count_before_clear = 0
            if (
                hasattr(plugin_instance, "pending_messages_cache")
                and chat_id in plugin_instance.pending_messages_cache
                and len(plugin_instance.pending_messages_cache[chat_id]) > 0
            ):
                # 🔧 修复：过滤过期的缓存消息，避免转正已过期的消息
                # 只转正生成前读取的记录，保留生成过程中到达的普通消息。
                active_objects = {id(msg) for msg in plugin_instance.pending_messages_cache[chat_id]}
                cached_messages_raw = [
                    item for item in pending_snapshot if id(item) in active_objects
                ]
                # 过滤掉窗口缓冲消息（主动对话保存只处理普通缓存）
                cached_messages_raw = [
                    msg
                    for msg in cached_messages_raw
                    if not (isinstance(msg, dict) and msg.get("window_buffered", False))
                ]
                cached_count_before_clear = len(cached_messages_raw)

                if debug_mode:
                    logger.info(
                        f"[主动对话保存] 发现 {cached_count_before_clear} 条待转正的缓存消息"
                    )

                # 只根据来源 ID 跳过已持久化的记录。
                for_save = history_record.unseen_cache(
                    history_record.own_records(history_list, unified_msg_origin, self_id),
                    cached_messages_raw,
                )
                for cached_msg in for_save:
                    if isinstance(cached_msg, dict) and "content" in cached_msg:
                        raw_content = ContextManager._content_to_safe_text(
                            cached_msg.get("content", "")
                        )

                        # 添加元数据（发送者信息、时间戳等）
                        sender_id = cached_msg.get("sender_id", "unknown")
                        sender_name = cached_msg.get("sender_name", "未知用户")
                        msg_timestamp = cached_msg.get(
                            "message_timestamp"
                        ) or cached_msg.get("timestamp")

                        # 构造带元数据的消息内容
                        if (
                            cls._include_timestamp
                            and cls._include_sender_info
                            and msg_timestamp
                        ):
                            try:
                                dt = datetime.fromtimestamp(msg_timestamp)
                                weekday_names = [
                                    "周一",
                                    "周二",
                                    "周三",
                                    "周四",
                                    "周五",
                                    "周六",
                                    "周日",
                                ]
                                weekday = weekday_names[dt.weekday()]
                                time_str = dt.strftime(f"%Y-%m-%d {weekday} %H:%M:%S")
                                formatted_content = f"[{time_str}] {sender_name}(ID: {sender_id}): {raw_content}"
                            except Exception:
                                formatted_content = (
                                    f"{sender_name}(ID: {sender_id}): {raw_content}"
                                )
                        elif cls._include_sender_info:
                            formatted_content = (
                                f"{sender_name}(ID: {sender_id}): {raw_content}"
                            )
                        else:
                            formatted_content = raw_content

                        # 清理系统提示词
                        formatted_content = (
                            MessageCleaner.clean_message(formatted_content)
                            or formatted_content
                        )

                        # 🔧 修复：支持多模态消息格式（包含图片URL）
                        cached_image_urls = cached_msg.get("image_urls", [])

                        if cached_image_urls:
                            # 有图片URL，构建多模态消息格式，并按 [图片]/[Image] 占位原位插入。
                            multimodal_content = (
                                ContextManager._build_multimodal_conversation_content(
                                    formatted_content, cached_image_urls
                                )
                            )
                            cached_messages_to_convert.append(
                                history_record.cache_entry(cached_msg, multimodal_content, self_id=self_id)
                            )

                            if debug_mode:
                                logger.info(
                                    f"[主动对话保存] 添加多模态缓存消息: 文本+{len(cached_image_urls)}张图片"
                                )
                        else:
                            # 无图片URL，使用普通文本格式
                            cached_messages_to_convert.append(
                                history_record.cache_entry(cached_msg, formatted_content, self_id=self_id)
                            )

                if debug_mode:
                    logger.info(
                        f"[主动对话保存] 准备转正 {len(cached_messages_to_convert)} 条缓存消息（去重后）"
                    )

            # 先添加转正的缓存消息（按时间顺序，在主动对话提示词之前）
            if cached_messages_to_convert:
                history_list.extend(cached_messages_to_convert)
                logger.info(
                    f"[主动对话保存] 已添加 {len(cached_messages_to_convert)} 条转正的缓存消息"
                )

            # 再添加主动对话的系统提示词和AI回复
            # 保存过滤清空 AI 正文时，仍按原有流程转正缓存并保留主动提示。
            history_list.append(history_record.entry("user", user_message, time.time(), self_id=self_id))
            if not is_duplicate_blocked and bot_message:
                # 身份提示：附加保存前缀
                _proactive_save_prefix = ""
                if cls._enable_identity_prompt and cls._identity_prompt_save_to_history:
                    _save_mode_p = cls._identity_prompt_save_group_mode
                    # 🆕 解析 bot 自身的群角色（主动对话保存前缀）
                    _proactive_save_role = ""
                    if cls._enable_group_role_display:
                        try:
                            _gid_sp = raw_id(chat_id)
                            _self_sp = str(self_id or "")
                            if _gid_sp and _self_sp:
                                _proactive_save_role = await GroupRoleResolver.resolve_role(
                                    None, _gid_sp, _self_sp
                                )
                        except Exception:
                            pass
                    _proactive_save_prefix = IdentityPromptBuilder.build_save_prefix(
                        self_name=_resolved_self_name,
                        self_id=str(self_id or ""),
                        group_name=None,
                        group_id=raw_id(chat_id),
                        save_group_mode=_save_mode_p,
                        group_role=_proactive_save_role,  # 🆕
                        log_prefix="[主动对话-保存前缀]",
                    )
                if _proactive_save_prefix:
                    bot_message = _proactive_save_prefix + bot_message
                history_list.append(history_record.entry("assistant", bot_message, time.time(), self_id=self_id))

            if debug_mode:
                logger.info(
                    f"[主动对话保存] 准备保存，缓存转正{len(cached_messages_to_convert)}条，总计 {len(history_list)} 条"
                )

            # 使用官方API保存（与主动回复逻辑一致）
            success = await ContextManager._try_official_save(
                cm, unified_msg_origin, curr_cid, history_list,
                expected_revision=getattr(conversation, "revision", None),
            )

            if success:
                logger.info(
                    f"✅ [主动对话保存] 成功保存到官方对话系统 (对话ID: {curr_cid}, 总消息数: {len(history_list)})"
                )
            else:
                logger.error("❌ [主动对话保存] 保存到官方对话系统失败")
                if debug_mode:
                    logger.info("[主动对话保存] 保存失败，缓存保留（待下次使用或清理）")

            # 主动对话成功转正的普通缓存也补写入 platform_message_history。
            # 仅兼容旧版；新平台自行控制群消息记录。
            if (
                success
                and cached_count_before_clear > 0
                and context
                and hasattr(context, "message_history_manager")
                and not ContextManager.uses_native_group_history(context, is_private)
            ):
                for cached_msg in for_save:
                    try:
                        if (
                            not isinstance(cached_msg, dict)
                            or "content" not in cached_msg
                        ):
                            continue
                        msg_content = cached_msg.get("content", "")
                        if msg_content == "":
                            continue
                        message_chain_dict = (
                            ContextManager._build_platform_history_content(
                                msg_content, cached_msg.get("image_urls", [])
                            )
                        )
                        await ContextManager.insert_platform_history_for_cache_message(
                            context=context,
                            platform_id=used_platform,
                            user_id=raw_id(chat_id),
                            content=message_chain_dict,
                            sender_id=cached_msg.get("sender_id", "unknown"),
                            sender_name=cached_msg.get("sender_name", "未知用户"),
                            message_id=history_record.record_id(cached_msg),
                            log_prefix="主动对话保存",
                        )
                        if debug_mode:
                            logger.info(
                                f"[主动对话保存] platform_message_history 写入缓存转正消息成功: "
                                f"sender={cached_msg.get('sender_name', '未知')}, "
                                f"content_preview={msg_content[:80]}..."
                            )
                    except Exception as e:
                        logger.warning(
                            f"[主动对话保存] platform_message_history 写入缓存转正消息失败 "
                            f"(sender={cached_msg.get('sender_name', '未知')}): {e}"
                        )

            # 同时保存到自定义历史（用于兼容）
            # 注意：需要在清空缓存之前保存，所以使用之前获取的 cached_messages_raw
            try:
                file_path = None
                if success and ContextManager._is_custom_storage_enabled():
                    file_path = ContextManager._get_storage_path(
                        used_storage_platform_name, is_private, chat_id
                    )
                # 🔧 修复：检查 file_path 是否为 None
                if file_path is None:
                    if debug_mode:
                        logger.warning(
                            "[主动对话保存] 无法获取存储路径，跳过保存到自定义历史"
                        )
                else:
                    history = []

                    # 🔧 修复：先保存缓存转正的消息到自定义历史
                    # 使用之前获取的 cached_messages_raw（在清空缓存之前获取的
                    if cached_count_before_clear > 0:
                        # 与官方会话使用完全相同的来源快照。
                        for cached_msg in for_save:
                            if isinstance(cached_msg, dict) and "content" in cached_msg:
                                try:
                                    cached_astrbot_msg = AstrBotMessage()
                                    cached_astrbot_msg.message_str = cached_msg.get(
                                        "content", ""
                                    )
                                    cached_astrbot_msg.platform_name = (
                                        used_storage_platform_name
                                    )
                                    cached_astrbot_msg.timestamp = history_record.epoch(
                                        cached_msg.get("message_timestamp") or cached_msg.get("timestamp")
                                    )
                                    cached_astrbot_msg.type = (
                                        MessageType.GROUP_MESSAGE
                                        if not is_private
                                        else MessageType.FRIEND_MESSAGE
                                    )
                                    if not is_private:
                                        cached_astrbot_msg.group_id = raw_id(chat_id)
                                    cached_astrbot_msg.sender = MessageMember(
                                        user_id=cached_msg.get("sender_id", "unknown"),
                                        nickname=cached_msg.get(
                                            "sender_name", "未知用户"
                                        ),
                                    )
                                    cached_astrbot_msg.self_id = self_id or ""
                                    cached_astrbot_msg.session_id = raw_id(chat_id)
                                    cached_astrbot_msg.message_id = history_record.record_id(cached_msg)
                                    history.append(cached_astrbot_msg)
                                except Exception as e:
                                    logger.warning(
                                        f"[主动对话保存] 转换缓存消息到自定义历史失败: {e}"
                                    )

                    # 保存主动对话系统提示
                    system_msg = AstrBotMessage()
                    system_msg.message_str = user_message
                    system_msg.platform_name = used_storage_platform_name
                    system_msg.timestamp = int(time.time())
                    system_msg.type = (
                        MessageType.GROUP_MESSAGE
                        if not is_private
                        else MessageType.FRIEND_MESSAGE
                    )
                    if not is_private:
                        system_msg.group_id = raw_id(chat_id)
                    system_msg.sender = MessageMember(user_id="system", nickname="系统")
                    system_msg.self_id = self_id or ""
                    system_msg.session_id = raw_id(chat_id)
                    system_msg.message_id = f"system_{int(time.time())}"

                    history.append(system_msg)
                    # 只追加本轮记录，遵守用户配置的每会话上限。
                    for item in history:
                        await asyncio.to_thread(
                            ContextManager._append_message_to_file,
                            file_path,
                            ContextManager._message_to_dict(item),
                        )
                    await asyncio.to_thread(
                        ContextManager._trim_messages_in_file,
                        file_path,
                        ContextManager._get_effective_storage_limit(),
                    )

                    if debug_mode:
                        logger.info("主动对话系统提示和缓存消息已保存到自定义历史记录")
            except Exception as e:
                logger.warning(f"保存系统提示到自定义历史失败: {e}")

            # 与官方会话共用同一份保存正文，不能从发送内容重新生成。
            if not is_duplicate_blocked and bot_message:
                try:
                    await ContextManager.save_bot_message_by_params(
                        platform_name=used_storage_platform_name,
                        is_private=is_private,
                        chat_id=chat_id,
                        bot_message_text=bot_message,
                        self_id=self_id or "bot",
                        context=context,
                        platform_id=used_platform,
                    )
                    if debug_mode:
                        logger.info("AI回复消息已保存到自定义历史记录")
                except Exception as e:
                    logger.warning(f"保存AI回复到自定义历史失败: {e}")
            elif debug_mode:
                logger.info("[主动对话保存] 回复为空或已被拦截，跳过自定义 AI 历史")

            # 🔧 修复并发问题：清空缓存时，只清理已保存的消息，保留处理期间新进来的消息
            # 只处理本轮快照中的对象，不按时间清空同秒到达的其他消息。
            if success and cached_count_before_clear > 0:
                if (
                    hasattr(plugin_instance, "pending_messages_cache")
                    and chat_id in plugin_instance.pending_messages_cache
                ):
                    if cached_messages_raw:
                        saved_objects = {id(item) for item in cached_messages_raw}
                        new_cache = [
                            msg
                            for msg in plugin_instance.pending_messages_cache[chat_id]
                            if id(msg) not in saved_objects
                            or (
                                isinstance(msg, dict)
                                and msg.get("window_buffered", False)
                            )
                        ]
                        cleared_count = len(
                            plugin_instance.pending_messages_cache[chat_id]
                        ) - len(new_cache)
                        plugin_instance.pending_messages_cache[chat_id] = new_cache

                        if len(new_cache) > 0:
                            logger.info(
                                f"[主动对话保存] 已清理 {cleared_count} 条已保存的缓存消息，"
                                f"保留 {len(new_cache)} 条后续消息（并发保护）"
                            )
                        else:
                            logger.info(
                                f"[主动对话保存] 已清空消息缓存: {cleared_count} 条"
                            )

            # ========== 步骤8: 记录和激活临时概率提升 ==========
            cls.record_bot_reply(chat_key, is_proactive=True)

            boost_value = cls._proactive_temp_boost_probability
            boost_duration = cls._proactive_temp_boost_duration
            cls.activate_temp_probability_boost(chat_key, boost_value, boost_duration)

        except Exception as e:
            logger.error(
                f"{format_ai_error(e, '主动对话-发送/保存')}",
                exc_info=True,
            )
            logger.info(
                "[主动对话] 发送或保存阶段出错，跳过本次主动对话（不影响打分/概率/冷淡期机制）"
            )
        finally:
            # ========== 🆕 并发保护：清除主动对话处理标记 ==========
            # 🔒 使用锁保护删除操作，避免与并发检测冲突
            if hasattr(plugin_instance, "proactive_processing_sessions") and hasattr(
                plugin_instance, "concurrent_lock"
            ):
                async with plugin_instance.concurrent_lock:
                    if chat_id in plugin_instance.proactive_processing_sessions:
                        del plugin_instance.proactive_processing_sessions[chat_id]
                        if cls._debug_mode:
                            logger.info(
                                f"🔓 [主动对话-并发保护] 已清除会话 {chat_id} 的主动对话处理标记"
                            )
                    flow_owner = getattr(plugin_instance, "_chat_flow_owners", {}).get(
                        chat_id
                    )
                    if flow_owner and flow_owner.get("owner") == "proactive":
                        plugin_instance._chat_flow_owners.pop(chat_id, None)
                        if cls._debug_mode:
                            logger.info(
                                f"🔓 [主动对话-并发保护] 已清除会话 {chat_id} 的 flow owner=proactive"
                            )
            elif hasattr(plugin_instance, "proactive_processing_sessions"):
                # 兜底：如果没有 concurrent_lock（旧版本），直接删除（不安全但保持兼容）
                if chat_id in plugin_instance.proactive_processing_sessions:
                    del plugin_instance.proactive_processing_sessions[chat_id]
                    if cls._debug_mode:
                        logger.info(
                            f"🔓 [主动对话-并发保护] 已清除会话 {chat_id} 的主动对话处理标记（无锁）"
                        )
                if hasattr(plugin_instance, "_chat_flow_owners"):
                    flow_owner = plugin_instance._chat_flow_owners.get(chat_id)
                    if flow_owner and flow_owner.get("owner") == "proactive":
                        plugin_instance._chat_flow_owners.pop(chat_id, None)

    # ========== 状态持久化 ==========

    @classmethod
    def _save_states_to_disk(cls):
        """保存状态到磁盘"""
        if not cls._data_dir:
            return

        try:
            data_dir = Path(cls._data_dir)
            data_dir.mkdir(parents=True, exist_ok=True)

            state_file = data_dir / "proactive_chat_states.json"

            # 清理过期的状态（超过7天未活动的群）
            current_time = time.time()
            clean_threshold = 7 * 24 * 3600  # 7天

            cleaned_states = {
                key: value
                for key, value in cls._chat_states.items()
                if current_time - value.get("last_user_message_time", 0)
                < clean_threshold
            }

            with open(state_file, "w", encoding="utf-8") as f:
                json.dump(cleaned_states, f, ensure_ascii=False, indent=2)

            logger.info(f"[状态持久化] 已保存 {len(cleaned_states)} 个群聊状态")

        except Exception as e:
            logger.error(f"[状态持久化] 保存失败: {e}")

    @classmethod
    def _load_states_from_disk(cls):
        """从磁盘加载状态"""
        if not cls._data_dir:
            return

        try:
            state_file = Path(cls._data_dir) / "proactive_chat_states.json"

            if state_file.exists():
                with open(state_file, "r", encoding="utf-8") as f:
                    cls._chat_states = json.load(f)

                # 🔧 清理启动时的临时状态，防止误判为失败
                # 只保留持久化的长期数据（如互动评分），清理连续尝试等临时状态
                for chat_key, state in cls._chat_states.items():
                    state["proactive_attempts_count"] = 0  # 清零连续尝试计数
                    state["last_proactive_content"] = None  # 🆕 清空上一次主动对话内容
                    state["proactive_active"] = False  # 重置活跃标记
                    state["proactive_outcome_recorded"] = False  # 重置结果记录标记
                    state["is_in_cooldown"] = False  # 清除冷却状态
                    state["cooldown_until"] = 0
                    # 保留 interaction_score, consecutive_failures, consecutive_successes 等持久化数据

                logger.info(
                    f"[状态持久化] 已加载 {len(cls._chat_states)} 个群聊状态（已清理临时状态）"
                )
            else:
                logger.info("[状态持久化] 未找到历史状态文件")

        except Exception as e:
            logger.error(f"[状态持久化] 加载失败: {e}")
