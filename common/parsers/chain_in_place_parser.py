"""通用消息链原位解析器。

消息解析采用“工作链 + 原位替换”的策略：
    原始消息内容 -> build_working_chain 复制成 list -> 每个槽位替换成 text 段 -> render

这样做可以保留用户消息里各组件的相对顺序。例如“文字 + 图片 + @某人 + 引用”不会被
拆成几个摘要区域，而是在原来的位置变成可读文本。
"""

from __future__ import annotations

from typing import Any

from .component_fallback import (
    recover_mapping_segment,
    replace_failed_component_slot,
)
from .component_normalizer import normalize_segment
from .component_slot_parser import parse_component_at
from .parser_runtime import ParserRuntime
from .placeholders import UNKNOWN_SEGMENT
from ..utils.logging import log_detail


async def parse_chain_in_place(chain: list[Any], runtime: ParserRuntime) -> list[Any]:
    """按顺序解析并原位替换消息链中的每一个组件。

    参数:
        chain: 可修改的工作链列表；每个槽位会被单独解析。
        runtime: 本轮解析共享上下文，包含当前作用域、自身身份、API 入口和嵌套深度。

    副作用:
        会依次替换 chain 中所有可识别组件，确保多个 @、图片、文件等仍停留在原位置。

    返回:
        同一个 chain 对象，方便上层继续渲染。
    """

    # chain_length 是进入本函数时的槽位数量。解析过程只会把某个槽位替换成 text 段，
    # 不会插入或删除槽位，因此固定初始长度可以保证每个原始槽位恰好处理一次。
    chain_length = len(chain)

    # 使用 range(index) 传索引，而不是 `for segment in chain` 直接拿元素，是因为
    # parse_component_at 的职责就是改写 chain[index]。如果直接迭代元素，就只能看到
    # 改写前的对象，无法把结果稳定写回原位置。
    for index in range(chain_length):
        # 保存失败前的原组件。具体 handler 正常只会在成功后替换槽位，但这里仍不能依赖
        # 所有未来解析器都遵守这一实现细节；fallback 应始终依据原组件选择语义占位。
        original_segment = chain[index]
        try:
            # 正常路径只调用一次完整槽位解析器，避免对动态 property 做无意义的双重读取。
            await parse_component_at(chain, index, runtime)
            continue
        except Exception as exc:
            # 组件槽位解析失败属于良性逐槽降级：占位文本会保留槽位存在，且平台坏组件
            # 可能高频触发；因此观测走详细日志，阶段级失败仍由编排器恒显告警。
            log_detail(
                None,
                "[ChatPlus] 组件槽位解析失败，已按类型写回稳定占位: %s",
                exc,
            )
            # 异常后再单独复核原组件能否归一化。若这里成功，说明类型/data 本身可读，
            # 失败来自具体 handler；此时不能重跑 handler，否则可能重复消耗平台 API。
            normalization_failed = False
            try:
                seg_type, _ = normalize_segment(original_segment)
            except Exception as exc:
                log_detail(None, "[ChatPlus] 失败槽位归一化复核失败，尝试公共恢复: %s", exc)
                normalization_failed = True
                seg_type = ""

        if normalization_failed:
            try:
                recovered_segment = recover_mapping_segment(original_segment)
            except Exception as exc:
                log_detail(None, "[ChatPlus] 槽位公共恢复失败，继续写回稳定占位: %s", exc)
                recovered_segment = None
            if recovered_segment is None:
                # 无法恢复时只降级当前槽位；循环继续处理 index + 1。
                _replace_failed_slot_safely(
                    chain,
                    index,
                    segment=original_segment,
                )
                continue
            chain[index] = recovered_segment
            recovered_type = ""
            try:
                # 恢复结果必须重新通过正常归一化，不能把原始底层值直接当成可信 data。
                recovered_type, _ = normalize_segment(recovered_segment)
                await parse_component_at(chain, index, runtime)
                continue
            except Exception as exc:
                log_detail(None, "[ChatPlus] 槽位恢复后重解析失败，已写类型占位: %s", exc)
                _replace_failed_slot_safely(
                    chain,
                    index,
                    segment=original_segment,
                    seg_type=recovered_type,
                )
                continue

        # 每一个槽位拥有独立异常边界。一个媒体/身份/API/动态代理异常只会把自己的
        # 原位置写成类型占位，绝不能跳过同条消息后面的普通文本或其他组件。
        _replace_failed_slot_safely(
            chain,
            index,
            segment=original_segment,
            seg_type=seg_type,
        )
    return chain


def _replace_failed_slot_safely(
    chain: list[Any],
    index: int,
    *,
    segment: Any,
    seg_type: Any = "",
) -> None:
    """类型占位自身失效时，仍只替换当前槽位并继续处理后文。"""

    try:
        replace_failed_component_slot(chain, index, segment=segment, seg_type=seg_type)
    except Exception as exc:
        log_detail(None, "[ChatPlus] 槽位类型占位失败，写入最终未知占位: %s", exc)
        # 最后一层不再读取组件、格式化字段或复用可能已失败的占位构造器。
        chain[index] = {"type": "text", "data": {"text": UNKNOWN_SEGMENT}}
