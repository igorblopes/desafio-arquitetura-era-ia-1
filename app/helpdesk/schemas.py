from datetime import date

from pydantic import BaseModel, Field


class TicketInput(BaseModel):
    ticket_id: str = Field(min_length=1)
    text: str = Field(min_length=1)


class Classification(BaseModel):
    ticket_id: str
    category: str
    priority: str


class OrderData(BaseModel):
    ticket_id: str
    order_number: str | None
    product: str | None


class PeriodInput(BaseModel):
    start: date
    end: date


class Topic(BaseModel):
    topic: str
    count: int
    examples: list[str]


class TopicsReport(BaseModel):
    start: date
    end: date
    total_tickets: int
    topics: list[Topic]


# F3 assíncrona (Passo 15): só documentação do contrato (OpenAPI). O resultado continua
# sendo TopicsReport, igual ao da v1.
class ReportAccepted(BaseModel):
    job_id: str
    state: str


class ReportStatus(BaseModel):
    state: str                     # pending | running | failed (done responde 303)
    progress: str | None = None    # "<tickets de lotes concluídos>/<tickets do período>"
    reason: str | None = None      # só em failed
    code: str | None = None        # só em failed
