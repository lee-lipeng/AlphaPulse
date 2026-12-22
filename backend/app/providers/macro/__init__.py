"""全球宏观经济分析零付费数据源适配器包。"""

from app.providers.macro.base import MACRO_SERIES_CATALOG, MacroSeriesSpec
from app.providers.macro.domestic_em_provider import DomesticMacroMirrorProvider
from app.providers.macro.overseas_official_provider import OverseasOfficialMacroProvider
from app.providers.macro.phase2_official_provider import Phase2OfficialMacroProvider

__all__ = [
    "MACRO_SERIES_CATALOG",
    "MacroSeriesSpec",
    "DomesticMacroMirrorProvider",
    "OverseasOfficialMacroProvider",
    "Phase2OfficialMacroProvider",
]
