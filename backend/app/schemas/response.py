"""REST 响应基础模型。保留扩展字段，未提供的可选字段不补 null。"""

from pydantic import BaseModel, ConfigDict


class ResponsePayload(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)
