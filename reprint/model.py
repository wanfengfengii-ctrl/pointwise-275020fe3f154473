"""异地复印工单的领域模型与共用约定。

工单由持有清样的校样台签发，内容自包含，可复制或下载后带到独立运行的印台库。
印台只办理第二版：第一笔实涂是固定底印依据，第二笔实涂是本次要压的第二版。
"""
from dataclasses import dataclass
import re

from paper.grid import Cell, GridShape


ORDER_PREFIX = 'W-'
RECEIPT_PREFIX = 'RC-'
REGISTRATION_PREFIX = 'H-'

BASE_ROLE = 'base'
SECOND_ROLE = 'second'

POLICY_PRE = 'pre'        # 印前核位：只认本次装夹
POLICY_POST = 'post'      # 印后点收：只凭该印张该次实压的随纸边条
POLICY_BOTH = 'both'      # 同台两种依据均可办理（演示与兼容入口）

POLICY_LABELS = {
    POLICY_PRE: '印前核位',
    POLICY_POST: '印后点收',
    POLICY_BOTH: '印前核位 / 印后点收',
}

# 核交 409 时页面上的业务状态：待核与错位必须可区分，串件与依据未知另给原因。
STATE_PENDING = 'pending'      # 待核：边条缺失/无读数、装夹已变未重核、尚未装夹
STATE_MISPLACED = 'misplaced'  # 错位：实际覆盖与工单第二版逐格不符
STATE_MIXED = 'mixed'          # 串件：印张、边条或实压不属于同一笔/同一张纸
STATE_UNKNOWN = 'unknown'      # 依据或实压编号无读数


class ReprintError(ValueError):
    """复印业务的可展示错误基类。"""


class ReprintNotEligible(ReprintError):
    """清样的原实涂不是恰好两笔，不能签发单张复印工单。"""


class OrderNotFound(LookupError):
    pass


class ReceiptNotFound(LookupError):
    pass


class RegistrationNotFound(LookupError):
    pass


class ReprintConflict(ReprintError):
    """核交被拒：HTTP 409，带可区分的业务状态与原因。"""

    def __init__(self, state: str, reason: str, message: str,
                 order_id: str | None = None):
        super().__init__(message)
        self.state = state
        self.reason = reason
        self.order_id = order_id

    @property
    def message(self) -> str:
        return str(self)


@dataclass(frozen=True)
class ReprintStroke:
    seq: int                       # 在原清样应用序列中的位置（从 1 起）
    role: str                      # base（固定底印）或 second（第二版）
    sample_id: str                 # 两笔实涂的原号，如 S-1
    colour: str                    # 色号，如 blue
    cells: tuple[Cell, ...]        # 格范围（一基行列坐标，按行排列）
    receipt: str | None = None     # 原实涂回执号（如有）


@dataclass(frozen=True)
class ReprintOrder:
    number: int                    # 工单号内部序号
    order_id: str                  # 工单号，如 W-1
    proof_number: int             # 原清样序号
    proof_id: str                  # 原清样号，如 Q-1
    paper_id: str                  # 原纸样号
    sheet: str                     # 固定实际印张号
    shape: GridShape               # 尺寸（行数、列数）
    strokes: tuple[ReprintStroke, ...]
    ticket: str                    # 自包含便携工单（规范 JSON 文本）

    @property
    def base(self) -> ReprintStroke:
        return self.strokes[0]

    @property
    def second(self) -> ReprintStroke:
        return self.strokes[1]


@dataclass(frozen=True)
class Registration:
    number: int
    reg_id: str                    # 核位号，如 H-1
    order_id: str
    clamp_number: int              # 本次装夹号
    clamp_sheet: str
    mark: str                      # 装向标 N/S（夹具读数）
    expected_cells: tuple[Cell, ...]
    actual_cells: tuple[Cell, ...]
    verdict: str                   # aligned / misplaced


@dataclass(frozen=True)
class ReprintReceipt:
    number: int
    receipt_id: str                # 复印执号，如 RC-1
    order_id: str
    proof_id: str
    sheet: str
    impression_no: int             # 实压号（夹具实压序号）
    second_cells: tuple[Cell, ...] # 第二层实压格（逐格相符后的实际覆盖）
    sample_ids: tuple[str, ...]   # 两笔原实涂号
    colours: tuple[str, ...]       # 两笔色号（按应用序）
    basis_kind: str                # registration / strip
    basis_ref: str                 # 核位号或随纸边条号
    basis_mark: str | None         # 采用依据上的装向标
    rule: str                      # 印前核位 / 印后点收
    created_at: str


def parse_number_ref(value: str, prefix: str) -> int:
    """接受 ``Q-1``、``q-1`` 或裸数字 ``1``，返回内部序号。"""
    text = str(value or '').strip()
    if not text:
        raise ValueError(f'请提供 {prefix} 编号。')
    if re.fullmatch(r'\d+', text):
        return int(text)
    if text[:len(prefix)].upper() == prefix.upper():
        tail = text[len(prefix):].strip()
        if re.fullmatch(r'\d+', tail):
            return int(tail)
    raise ValueError(f'编号须写作 {prefix}数字。')


def parse_order_ref(value: str) -> int:
    return parse_number_ref(value, ORDER_PREFIX)


def parse_receipt_ref(value: str) -> int:
    """复印执查询宽松接受 RC-1 / J-1 / 1，统一落到执号序号。"""
    text = str(value or '').strip()
    if re.fullmatch(r'\d+', text):
        return int(text)
    match = re.search(r'(\d+)\s*$', text)
    if match:
        return int(match.group(1))
    raise ValueError('复印执号须以编号数字结尾，如 RC-1。')


def parse_impression_ref(value: str) -> int:
    text = str(value or '').strip()
    if re.fullmatch(r'\d+', text):
        return int(text)
    match = re.search(r'(\d+)\s*$', text)
    if match:
        return int(match.group(1))
    raise ValueError('实压号须为十进制整数。')


def validate_sheet(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError('请提供实际印张号。')
    sheet = value.strip()
    if len(sheet) > 120 or not sheet.isprintable():
        raise ValueError('印张号长度或字符无效。')
    return sheet
