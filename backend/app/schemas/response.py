"""REST 响应基础模型。保留扩展字段，未提供的可选字段不补 null。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

# 仅用于来源、分类、题材等公开维度，业务数据仍由各响应模型逐项声明。
CategoryKey = Annotated[str, Field(pattern=r"^.{1,96}$")]


class ResponsePayload(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)
