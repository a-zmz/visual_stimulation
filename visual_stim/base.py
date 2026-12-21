"""
Objects that represents metadata from a session.
"""
import re
from pathlib import Path

from enum import IntFlag, IntEnum, auto, unique, Flag
from functools import reduce
from itertools import product
from operator import or_
import numpy as np

import pandas as pd

from common_utils import str_utils

_COMBINED = {}  # property class -> combined label class


class BaseMeta:
    """
    Base class represents meta from a single session.
    """

    def __init__(self, meta_path, name=None):
        self.name = name

        if isinstance(meta_path, (str, Path)):
            self.meta = self.get_meta(meta_path)
            self.meta_path = meta_path
        else:
            self.meta = meta_path
            self.meta_path = None

        # date
        self.date = self.meta_item("date")
        # bodyweight (g)
        self.bodyweight = float(self.meta_item("bodyweight"))
        # bodyweight / baseline weight ratio (%)
        self.bw_ratio = float(self.meta_item("bodyweight/baseline")) * 100

        # food restriction condition group
        self.condition = self.meta_item("condition")

        # food restriction stage
        self.fr_stage = self.meta_item("fr_stage")
        # food weight (g)
        self.food_weight = FoodWeight.from_str(self.meta_item("food_weight"))
        # recording notes
        self.notes = self.meta_item("notes")


    def meta_item(self, index):
        """
        Allow indexing directly into the metadata.
        """
        try:
            return self.meta.loc[index, :].values[0]
        except KeyError:
            return MISSING_VALUE


    @staticmethod
    def get_meta(meta_path):
        # read meta file
        df = pd.read_csv(
            meta_path,
            sep="\t+",
            engine="python",
            header=None,
        )
        # fill NaN with string
        df = df.fillna("None")
        # drop duplicated rz_start
        df = df.drop_duplicates()

        # use first column as index
        meta = df.set_index(0)
        # remove punctuations in the index and values
        meta[1] = list(map(str_utils.remove_punctuation,
                           meta[1].values.astype(str)))
        meta.index = list(map(str_utils.remove_punctuation, meta.index))
        # remove content after bracket in meta names
        meta.index = list(map(str_utils.remove_bracket, meta.index.values))
        
        return meta


"""
>>> to allow combine visual stim properties into one label >>>
"""
def _bits(x):
    """Each set bit of x, lowest first."""
    x = int(x)
    while x:
        b = x & -x
        yield b
        x ^= b

def as_label(x):
    """Property member -> combined label. Combined labels and VR flags pass through."""
    if isinstance(x, PropertyFlag):
        if type(x) not in _COMBINED:
            raise TypeError(f"{type(x).__name__} is not part of any combine() call")
        return _COMBINED[type(x)].from_parts(x)
    return x

def combine(name, spec, module=None):
    """Build one label class from separate PropertyFlag classes.

    spec: [(field_name, PropertyClass, reserved_bits), ...], packed in order.
    Reserved widths mean adding a value to one property never moves the others.
    """
    members, layout, offset = {}, {}, 0

    def put(key, value):
        if key in members:
            raise ValueError(f"'{key}' is defined in two places; rename one")
        members[key] = value

    for field, prop, width in spec:
        singles = [m.value for m in prop.__members__.values()
                   if m.value and not m.value & (m.value - 1)]
        if max(singles).bit_length() > width:
            raise ValueError(f"{prop.__name__} needs more than {width} bits")
        for key, m in prop.__members__.items():
            if m.value:
                # values and combos
                put(key, m.value << offset)
        # field mask, e.g. Stim.direction
        put(field, reduce(or_, singles) << offset)
        layout[prop] = (field, offset, width)
        offset += width
    if offset > 63:
        raise ValueError(f"layout uses {offset} bits; int64 allows 63")

    cls = CombinedFlag(name, members, module=module)
    cls._layout = layout
    _COMBINED.update(dict.fromkeys(layout, cls))
    return cls

def _combined_or(self, other):
    """
    Stim | x and x | Stim: shift PropertyFlag members into their own field first.
    """
    if isinstance(other, PropertyFlag):
        other = type(self).from_parts(other)
    elif isinstance(other, Flag) and not isinstance(other, type(self)):
        raise TypeError(
            f"can't combine {type(self).__name__} with {type(other).__name__}"
        )
    elif not isinstance(other, int):
        return NotImplemented
    # plain ints: no nested flag objects
    return type(self)(int(self) | int(other))

def conditions(query):
    """
    Designed conditions a query selects. Use it to check a query before
    aligning.
    """
    return [Stim(int(c)) for c in VALID[match(VALID, as_label(query))]]

def label_trial(stim_type, angle=None, row=0, col=0, status=None, sf=None,
    movie_type=None):
    """
    Raw values of one trial -> Stim label. Unknown values raise KeyError.
    (row, col) = (0, 0) maps to FULL_SCREEN through the ROW_0_COL_0 alias.
    """
    parts = [stim_type, StimulusPosition[f"ROW_{int(row)}_COL_{int(col)}"]]

    if angle is not None:
        parts.append(Direction.from_value(angle))

    if sf is not None:
        parts.append(SpatialFrequency.from_value(sf))

    if movie_type is not None:
        parts.append(Movie.from_str(movie_type))

    return Stim.from_parts(*parts)


def get_stim_labels(trials, stim_type):
    """
    Trial table (one row per trial) -> Stim ints, validated against EXP_DESIGN.
    """
    cols = {k: c for k, c in RAW[stim_type].items() if c in trials}
    labels = np.array(
        [int(label_trial(
            stim_type,
            **{k: trials.loc[idx,c] for k, c in cols.items()}
        )) for idx in trials.index],
        dtype=np.int64,
    )
    # raises with condition names if anything is off
    validate_labels(labels)

    return labels

def validate_labels(labels):
    """Every trial must carry exactly one designed condition label."""
    v = np.atleast_1d(np.asarray(labels, dtype=np.int64))
    bad = np.unique(v[~np.isin(v, VALID)])
    if not bad.size:
        return
    lines = []
    for b in bad[:5]:
        lab = Stim(int(b))
        st = lab.get(StimulusType)
        design = EXP_DESIGN.get(st)
        if design is None:
            lines.append(
                f"{lab.describe()}: no EXP_DESIGN entry for stim type {st!r}"
            )
        else:
            extra = Stim(int(lab) & ~int(design)).describe()
            lines.append(
                f"{lab.describe()}: not in EXP_DESIGN[{st.name}]"
                + (f" (missing {extra})"
                if extra else " (check one bit per field)")
            )
    raise ValueError(
        f"{bad.size} label(s) outside the design:\n  " + "\n  ".join(lines)
    )

    return None

def match(values, query):
    """
    Boolean mask of labels matching `query`.

    Stim (has fields()): OR within a field, AND across fields; fields the query
    doesn't mention are wildcards. Other flags (TrialTypes): (v & q) != 0.
    """
    query = as_label(query)
    if not isinstance(query, IntFlag):
        raise TypeError(f"expected a flag member, got {type(query).__name__}")
    q = int(query)
    if q == 0:
        raise ValueError("an empty query matches nothing")
    v = np.asarray(values, dtype=np.int64)
    fields = query.fields() if hasattr(query, "fields") else (q,)
    hit = np.ones(v.shape, dtype=bool)
    for f in fields:
        qf = q & int(f)
        if qf:
            hit &= (v & qf) != 0

    return hit

def members(flag):
    """Single-bit members of a property flag, in bit order.

    members(Direction.step45) -> [D0, D45, D90, D135, D180, D225, D270, D315]
    """
    singles = {}
    for m in type(flag).__members__.values():
        if m.value and not m.value & (m.value - 1):
            singles.setdefault(m.value, m)     # first-defined name wins over aliases
    return [singles[b] for b in _bits(flag)]


class _FlagMeta(type(IntFlag)):
    """Python >= 3.11 re-installs Flag.__or__ on every new Flag class, discarding
    an __or__ inherited from a base class. Re-apply ours afterwards."""
    def __new__(mcls, *args, **kwargs):
        cls = super().__new__(mcls, *args, **kwargs)
        impl = getattr(cls, "_or", None)
        if impl is not None:
            cls.__or__ = cls.__ror__ = impl
        return cls

class PropertyFlag(IntFlag, metaclass=_FlagMeta):
    """Base for one stimulus property: one bit per value, lowercase members = combos."""

    def _or(self, other):
        # every property class starts at bit 0, so shift both into Stim first
        if isinstance(other, (PropertyFlag, CombinedFlag)) and type(other) is not type(self):
            return as_label(self) | as_label(other)
        return super().__or__(other)

class CombinedFlag(IntFlag):
    """Base for the label class generated by combine(). Don't add members here."""

    @classmethod
    def fields(cls):
        """Field masks: match() ORs within a field and ANDs across fields."""
        return tuple(cls[name] for name, _, _ in cls._layout.values())

    @classmethod
    def from_parts(cls, *parts):
        value = 0
        for p in parts:
            if isinstance(p, cls):
                value |= int(p)
            elif type(p) in cls._layout:
                value |= int(p) << cls._layout[type(p)][1]
            else:
                raise TypeError(f"{type(p).__name__} is not part of {cls.__name__}")
        return cls(value)

    @classmethod
    def parse(cls, text):
        """'GRATINGS|D30|SF_016' -> label. For strings from configs or loops."""
        try:
            return reduce(or_, (cls[n.strip()] for n in text.split("|")))
        except KeyError as e:
            raise ValueError(f"{cls.__name__} has no member {e}") from None

    @classmethod
    def expand(cls, mask):
        """Every unique condition in `mask`: one bit from each field it touches."""
        m = int(mask)
        choices = [list(_bits(m & int(f))) for f in cls.fields() if m & int(f)]
        return [cls(sum(c)) for c in product(*choices)]

    def get(self, prop):
        """Read one property back: label.get(Direction) -> Direction.D90"""
        _, offset, width = type(self)._layout[prop]
        return prop((int(self) >> offset) & ((1 << width) - 1))

    def describe(self):
        """'RETINOTOPY|D90|ROW_1_COL_2|SF_004'"""
        names = {}
        for n, m in type(self).__members__.items():
            # first name wins: FULL_SCREEN, not ROW_0_COL_0
            names.setdefault(m.value, n)
        return "|".join(names.get(b, hex(b)) for b in _bits(self))
"""
<<< to allow combine visual stim properties into one label <<<
"""

class StimulusType(PropertyFlag):
    DARK = auto()
    RETINOTOPY = auto()
    GRATINGS = auto()
    MOVIE = auto()

    @classmethod
    def from_str(cls, value):
        return cls.__members__[value.strip().upper()]

    @property
    def in_dark(self) -> bool:
        return self == StimulusType.DARK


class Direction(PropertyFlag):
    D0 = auto()
    D30 = auto()
    D45 = auto()
    D60 = auto()
    D90 = auto()
    D120 = auto()
    D135 = auto()
    D150 = auto()
    D180 = auto()
    D210 = auto()
    D225 = auto()
    D240 = auto()
    D270 = auto()
    D300 = auto()
    D315 = auto()
    D330 = auto()

    ori_0 = D0 | D180
    ori_30 = D30 | D210
    ori_45 = D45 | D225
    ori_60 = D60 | D240
    ori_90 = D90 | D270
    ori_120 = D120 | D300
    ori_135 = D135 | D315
    ori_150 = D150 | D330

    cardinal = ori_0 | ori_90
    diagonal = ori_45 | ori_135

    # retinotopy set (8)
    step45 = cardinal | diagonal
    # gratings set (12)
    step30 = ori_0 | ori_30 | ori_60 | ori_90 | ori_120 | ori_150

    @classmethod
    def from_value(cls, value):
        return cls[f"D{int(value)}"]

    @property
    def deg(self):
        if not self.value or self.value & (self.value - 1):
            raise ValueError(f"{self!r} is not a single direction")
        return int(self.name[1:])


class StimulusPosition(PropertyFlag):
    """
    Position of stim on the screen.
    if screen is cut into smaller areas and stim only displayed in some areas,
        we define the position of stim here.

    NOTE in retinotopy, we have 3 x 4 cubes from top left of screen, 8
    orientations between 0 to 315 with 45 deg interval, 0.04 spatial frequency,
    1 temporal frequency.
    """
    # full screen
    FULL_SCREEN = ROW_0_COL_0 = auto()

    ROW_1_COL_1 = auto()
    ROW_1_COL_2 = auto()
    ROW_1_COL_3 = auto()
    ROW_1_COL_4 = auto()

    ROW_2_COL_1 = auto()
    ROW_2_COL_2 = auto()
    ROW_2_COL_3 = auto()
    ROW_2_COL_4 = auto()

    ROW_3_COL_1 = auto()
    ROW_3_COL_2 = auto()
    ROW_3_COL_3 = auto()
    ROW_3_COL_4 = auto()

    row1 = ROW_1_COL_1 | ROW_1_COL_2 | ROW_1_COL_3 | ROW_1_COL_4
    row2 = ROW_2_COL_1 | ROW_2_COL_2 | ROW_2_COL_3 | ROW_2_COL_4
    row3 = ROW_3_COL_1 | ROW_3_COL_2 | ROW_3_COL_3 | ROW_3_COL_4

    col1 = ROW_1_COL_1 | ROW_2_COL_1 | ROW_3_COL_1
    col2 = ROW_1_COL_2 | ROW_2_COL_2 | ROW_3_COL_2
    col3 = ROW_1_COL_3 | ROW_2_COL_3 | ROW_3_COL_3
    col4 = ROW_1_COL_4 | ROW_2_COL_4 | ROW_3_COL_4

    nasal = col1 | col2
    temporal = col3 | col4
    grid = nasal | temporal


class SpatialFrequency(PropertyFlag):
    SF_004 = auto()
    SF_016 = auto()

    @classmethod
    def from_value(cls, value: float) -> str:
        return cls[f"SF_{round(float(value) * 100):03d}"]

    @property
    def cpd(self):
        # SF_004 -> 0.04
        return int(self.name[3:]) / 100


class Movie(PropertyFlag):
    """
    We have 2 movies, both 60s.
    """
    # cage movie
    CAGE = auto() # 1

    # natural movie
    NATURAL = auto() # 2

    @classmethod
    def from_value(cls, value: int) -> str:
        return cls(value).name.lower()

    @classmethod
    def from_str(cls, value: str) -> str:
        return cls[str(value).strip().upper()]


class Events(IntFlag):
    """
    Defines events that could happen during vr sessions.

    Events members are in bit, and can be added on top of each other.
    """
    NONE = 0

    trial_start = auto() # 1 << 0 # 1

    # pre and post visual stim 5 mins in dark
    dark_on = auto() # 1 << 1 # 2
    dark_off = auto() # 1 << 2 # 4

    # inter trial interval
    gray_on = grey_on = auto() # 1 << 3 # 8
    gray_off = grey_off = auto() # 1 << 4 # 16

    # inter trial interval
    black_on = auto() # 1 << 5 # 32
    black_off = auto() # 1 << 6 # 64

    # drifting grating static. NOTE movies do not have static
    static_on = auto() # 1 << 7 # 128
    static_off = auto() # 1 << 8 # 256

    # drifting grating, for movie this is the first frame
    drift_on = auto() # 1 << 9 # 512
    drift_off = auto() # 1 << 10 # 1024

    trial_end = auto() # 1 << 11 # 2048

    session_start = auto() # 1 << 12 # 4096
    session_end = auto() # 1 << 13 # 8192


# Module level on purpose: inside the class body, a dict would become an enum
# member
_SCREEN_ALIASES = {"GRAY": "GREY"}

@unique
class ScreenStatus(IntEnum):
    UNKNOWN = 0
    UNIFORM = auto()  # U: uniform
    BLACK = auto()    # b: black screen
    GREY = auto()     # g: gray screen
    STATIC = auto()   # S: stationary grating
    FORWARD = auto()  # F: forward drifting grating
    BACKWARD = auto() # B: backward drifting grating
    MOVIE = auto()    # M: movie
    END = auto()      # E: end

    @classmethod
    def from_str(cls, value):
        key = str(value).strip().upper()
        key = _SCREEN_ALIASES.get(key, key)
        try:
            return cls[key]
        except KeyError:
            raise ValueError(f"unknown screen status {value!r}") from None

    @classmethod
    def from_abbr(cls, value):
        status_map = {
            "b": cls.BLACK,
            "g": cls.GREY,
            "U": cls.UNIFORM,
            "S": cls.STATIC,
            "F": cls.FORWARD,
            "B": cls.BACKWARD,
            "M": cls.MOVIE,
            "E": cls.END,
        }
        try:
            return status_map[value.strip()]
        except KeyError:
            return cls.UNKNOWN

    @property
    def uniform(self) -> bool:
        is_uniform = (ScreenStatus.GREY, ScreenStatus.BLACK, ScreenStatus.END)
        return self in is_uniform

    @property
    def static(self) -> bool:
        return self == ScreenStatus.STATIC

    @property
    def drifting(self) -> bool:
        is_drifting = (
            ScreenStatus.FORWARD,
            ScreenStatus.MOVIE,
            ScreenStatus.BACKWARD,
        )
        return self in is_drifting


class Stage(IntEnum):
    """
    Food restriction stages class represents stages.

    To map Stages[stage_str.strip().upper()]
    """
    NONE = 0
    PRE_FR = auto()
    FR = auto()
    POST_FR = auto()

    @classmethod
    def get_stage_val(cls, stage: str) -> int:
        return cls[stage.strip().upper()].value

    @classmethod
    def from_value(cls, value):
        if isinstance(value, cls):
            return value

        if isinstance(value, str):
            if value.lower() in cls.groups():
                return cls.groups()[value.lower()]

            if value.upper() in cls.__members__:
                return cls[value.upper()]

        raise ValueError(f"Unsupported level: {value}")

    @classmethod
    def from_values(cls, values):
        if isinstance(values, (str, cls)):
            values = [values]

        levels = []
        for level in values:
            parsed = cls.from_value(level)
            if isinstance(parsed, list):
                levels.extend(parsed)
            else:
                levels.append(parsed)

        return levels

    @classmethod
    def parse_session_stage(cls, value):
        if isinstance(value, cls):
            return value

        if isinstance(value, str):
            value = value.strip()

            if value.upper() in cls.__members__:
                return cls[value.upper()]

        raise ValueError(f"Unsupported concrete session stage: {value}")


class FoodWeight(IntEnum):
    AD_LIBITUM = 99
    FOOD_REMOVED = 0

    @classmethod
    def to_str(cls, value):
        try:
            return cls(value).name.lower()
        except ValueError:
            return str(value)

    @classmethod
    def from_str(cls, value):
        try:
            return cls.__members__[value.strip().upper()].value
        except ValueError:
            return value


class GratingWaveStyle(IntEnum):
    SQUARE_WAVE = 0
    SINE_WAVE = auto()

    @classmethod
    def from_value(cls, value: int) -> str:
        return cls(value).name.lower()


"""
>>> to combine visual stim properties into one label >>>
"""
# Which trial-table column feeds which property, per stim type
_GRATING_COLS = {"angle": "angle", "row": "row", "col": "col", "sf": "spatial_freq"}
RAW = {
    StimulusType.DARK: {},
    StimulusType.RETINOTOPY: _GRATING_COLS,
    StimulusType.GRATINGS: _GRATING_COLS,
    StimulusType.MOVIE: {"movie_type": "movie_type"},
}

Stim = combine(
   "Stim",
   [# field        class        reserved bits  used bits
    ("stim_type",    StimulusType,      6),       #4
    ("angle",        Direction,        20),       #16
    ("stim_pos",     StimulusPosition, 16),       #13
    ("spatial_freq", SpatialFrequency,  4),       #2
    ("movie_type",   Movie,             4),],     #2
    module=__name__,
)

# Python >= 3.11 gives every new Flag class the stock Flag.__or__, which ORs a
# PropertyFlag in unshifted. Install ours here, after Stim exists.
Stim.__or__ = Stim.__ror__ = _combined_or

# Source of truth for validation: built with from_parts, never with |
EXP_DESIGN = {
    StimulusType.DARK: Stim.from_parts(
        StimulusType.DARK, StimulusPosition.FULL_SCREEN,
    ),
    StimulusType.RETINOTOPY: Stim.from_parts(
        StimulusType.RETINOTOPY, Direction.step45, StimulusPosition.grid,
        SpatialFrequency.SF_004,
    ),
    StimulusType.GRATINGS: Stim.from_parts(
        StimulusType.GRATINGS, Direction.step30, StimulusPosition.FULL_SCREEN,
        Stim.spatial_freq,
    ),
    StimulusType.MOVIE: Stim.from_parts(
        StimulusType.MOVIE, StimulusPosition.FULL_SCREEN, Stim.movie_type,
    ),
}

CONDITIONS = {p: Stim.expand(mask) for p, mask in EXP_DESIGN.items()}
ALL_LABELS = [c for conds in CONDITIONS.values() for c in conds]
VALID = np.array([int(c) for c in ALL_LABELS], dtype=np.int64)

# for retinotopy, regardless of the stim direction
RETINO_POS_ONLY = Stim.expand(
    Stim.from_parts(
        StimulusType.RETINOTOPY, StimulusPosition.grid, SpatialFrequency.SF_004,
    )
)

def _self_check():
    """Import-time guards. Update the numbers here whenever EXP_DESIGN changes."""
    # 1. Operators: P|P must give a Stim, and Stim|P must shift into the right field
    got = StimulusType.GRATINGS | Direction.D0 | StimulusPosition.FULL_SCREEN
    want = Stim.from_parts(
        StimulusType.GRATINGS, Direction.D0, StimulusPosition.FULL_SCREEN
    )
    if type(got) is not Stim or int(got) != int(want):
        raise RuntimeError(f"Stim | PropertyFlag is broken: got {got!r}")

    # 2. Design expands to the expected number of unique conditions
    counts = {p.name: len(c) for p, c in CONDITIONS.items()}
    if counts != {"DARK": 1, "RETINOTOPY": 96, "GRATINGS": 24, "MOVIE": 2}:
        raise RuntimeError(f"unexpected condition counts {counts}")

    # 3. Queries select what users expect: OR within a field, AND across fields
    for query, expected in [
        # one retinotopy condition
        (StimulusPosition.ROW_1_COL_2 | Direction.D90, 1),
        # 30/210 deg x 2 SF
        (StimulusType.GRATINGS | Direction.ori_30, 4),
        (Direction.ori_90, 28), # 24 retinotopy + 4 gratings
        (StimulusPosition.FULL_SCREEN, 27), # dark + gratings + movies
        # 12 retinotopy + 1 grating
        (Direction.D90 | SpatialFrequency.SF_004, 13),
    ]:
        found = conditions(query)
        if len(found) != expected:
            raise RuntimeError(
                f"{query.describe()} selects {len(found)} conditions, "
                f"expected {expected}: {[c.describe() for c in found]}"
            )
    return None

_self_check()
"""
<<< to combine visual stim properties into one label <<<
"""

# NOTE
"""
# we could check the fields of Stim, i.e., see which parameters we used to
# encode the trial label:
Stim.fields()

# to encode label, we can do from text label:
t_label = 'RETINOTOPY|D45|ROW_1_COL_1|SF_004'
Stim.parse(t_label)

# to see the label in text, we can do:
Stim(int(v_label)).describe()

# to decode label and get each param value, we can do:
cond = Stim(int(label))
cond.get(Direction).deg   # 90
cond.get(StimulusPosition)        # Position.R0C1
cond.get(SpatialFreq).cpd # 0.04
cond.get(Movie)           # Movie(0) -> not a movie trial
"""
