from pydantic import BaseModel, ConfigDict, Field


class FlexiblePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")


class StockOutRequest(FlexiblePayload):
    item_id: int | str
    location_id: int | str | None = None
    quantity: float | int | str
    movement_type: str = Field(default="stock_out")  # stock_out | wastage
    reason: str = Field(default="")
    reference: str = Field(default="")


class VarianceResolveRequest(FlexiblePayload):
    reason: str
    action: str = Field(default="write_off_loss")  # write_off_loss | recount_requested
