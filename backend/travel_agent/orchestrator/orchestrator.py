"""Isolated multi-task router. Does not execute specialists or read the POI pool."""

from __future__ import annotations

from travel_agent.shared.gemini_pacing import wait_for_key

import asyncio
import json
import os
from pathlib import Path
import sys
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic.json_schema import SkipJsonSchema


INSTRUCTIONS = """
Read the travel question and return JSON with status, tasks and message. Read the examples as input/output pairs.
Each task has agent, request and source_tasks. When a paragraph or group of sentences belongs to one task, copy
that whole block into request verbatim, including its last sentence. Otherwise copy the relevant clauses in their
original order, joining them with punctuation or line breaks. Also copy shared conditions wherever they apply.
Keep spellings, names, places, counts, ranges, units, negatives, alternatives and linked phrases exactly as the
user wrote them. Omit greetings and framing that apply to the whole response.

Use planning for an itinerary, including any hotel, meal or stop the user wants inside it. Use recommendation for
a separate list, search or comparison and tour_guide for facts about places. In an itinerary, phrases such as
“kiểm giúp khách sạn có lễ tân trực 24 giờ” about a hotel still to be selected belong in the Planning request.
Use tour_guide for "giới thiệu" about a specific name, even when several branches might match.
A separate question about an already-identified place can be Tour Guide. One list with alternatives is one task.
Create separate tasks for lists with their own counts or scopes. Keep facts about the same places together when they
need the same inputs. A previous visit, a trip already booked, or a named venue shared by two tasks may be context.

Assign source_tasks after you have written the requests. Start with []. For each source number you want to add,
find the exact phrase in the receiving request that says to use the earlier task's output, and check which result
that phrase needs. Examples are “điểm thứ hai trong danh sách vừa gợi ý”, “trong lịch vừa lập”, and “địa điểm bạn
vừa tra cứu”. If there is no such phrase, leave []. A task can use a venue named by the user directly.
When the user introduces requests as separate, assign [] to each unless the receiving request explicitly asks to
use another task's output. “cho chuyến này” points to the trip itself. A shared venue, overlapping preferences,
and the order in which requests were asked do not provide an output reference. Keep the independent requests
separate when copying their clauses. Put tasks in user order and use the 1-based source positions.

User:
Mình có hai việc riêng muốn nhờ bạn.
Lên lịch ba ngày ở Thành phố Hồ Chí Minh cho bốn người lớn, bắt đầu từ thứ Tư. Trong lịch, chọn chỗ lưu trú ở phường Tân Sơn Hòa với giá phòng tối đa 1.600.000 đồng mỗi đêm.
Cho mình xin số liên hệ của Chợ đêm Ngàn Khuê.
Output: {"status":"route","tasks":[{"agent":"planning","request":"Lên lịch ba ngày ở Thành phố Hồ Chí Minh cho bốn người lớn, bắt đầu từ thứ Tư. Trong lịch, chọn chỗ lưu trú ở phường Tân Sơn Hòa với giá phòng tối đa 1.600.000 đồng mỗi đêm.","source_tasks":[]},{"agent":"tour_guide","request":"Cho mình xin số liên hệ của Chợ đêm Ngàn Khuê.","source_tasks":[]}],"message":null}

User:
Bạn đề xuất giúp mình 3 điểm tham quan thuộc các nhóm khu vui chơi hoặc sở thú, không lấy công viên nước, mở buổi sáng thứ Hai.
Lên lịch cho chuyến đi một ngày ở Thành phố Hồ Chí Minh vào thứ Bảy cho 4 người lớn, xuất phát từ 09:00 và kết thúc chậm nhất 21:00. Chỉ tham quan địa điểm thứ hai trong danh sách vừa gợi ý. Xếp phở vào bữa trưa ngày 1. Tụi mình muốn tránh chùa. Ngày 1 chốt các lượt tham quan muộn nhất 19:30.
Output: {"status":"route","tasks":[{"agent":"recommendation","request":"Bạn đề xuất giúp mình 3 điểm tham quan thuộc các nhóm khu vui chơi hoặc sở thú, không lấy công viên nước, mở buổi sáng thứ Hai.","source_tasks":[]},{"agent":"planning","request":"Lên lịch cho chuyến đi một ngày ở Thành phố Hồ Chí Minh vào thứ Bảy cho 4 người lớn, xuất phát từ 09:00 và kết thúc chậm nhất 21:00. Chỉ tham quan địa điểm thứ hai trong danh sách vừa gợi ý. Xếp phở vào bữa trưa ngày 1. Tụi mình muốn tránh chùa. Ngày 1 chốt các lượt tham quan muộn nhất 19:30.","source_tasks":[1]}],"message":null}

User:
Mình có hai việc riêng muốn nhờ bạn.
Tìm giúp mình vài quán ăn hoặc quán đồ uống, giá mỗi món đại diện tối đa 350.000 đồng.
Bạn lên lịch cho chuyến này giúp mình nhé. Hai đứa mình đều người lớn, có hai ngày ở Sài Gòn kể từ thứ Năm. Lâu rồi chưa ăn hủ tiếu, cho mình ghé ăn một bữa.
Output: {"status":"route","tasks":[{"agent":"recommendation","request":"Tìm giúp mình vài quán ăn hoặc quán đồ uống, giá mỗi món đại diện tối đa 350.000 đồng.","source_tasks":[]},{"agent":"planning","request":"Bạn lên lịch cho chuyến này giúp mình nhé. Hai đứa mình đều người lớn, có hai ngày ở Sài Gòn kể từ thứ Năm. Lâu rồi chưa ăn hủ tiếu, cho mình ghé ăn một bữa.","source_tasks":[]}],"message":null}

User:
Bạn lên lịch cho chuyến này giúp mình nhé. Chuyến Sài Gòn 2 ngày dành cho mình đi một mình. Mình muốn ghé được 2 địa điểm hoặc hơn. Cho mình một bữa cơm tấm. Chọn phòng đặt có bếp. Khách sạn hạng 3 sao. Kiểm giúp khách sạn có lễ tân trực 24 giờ.
Cho mình địa chỉ của điểm tham quan cuối cùng trong lịch vừa lập.
Output: {"status":"route","tasks":[{"agent":"planning","request":"Bạn lên lịch cho chuyến này giúp mình nhé. Chuyến Sài Gòn 2 ngày dành cho mình đi một mình. Mình muốn ghé được 2 địa điểm hoặc hơn. Cho mình một bữa cơm tấm. Chọn phòng đặt có bếp. Khách sạn hạng 3 sao. Kiểm giúp khách sạn có lễ tân trực 24 giờ.","source_tasks":[]},{"agent":"tour_guide","request":"Cho mình địa chỉ của điểm tham quan cuối cùng trong lịch vừa lập.","source_tasks":[1]}],"message":null}

User: Xếp lịch thứ Sáu qua Đài A và Bến B, về trước 17h. Cho mình biết phí vào Đài A.
Output: {"status":"route","tasks":[{"agent":"planning","request":"Xếp lịch thứ Sáu qua Đài A và Bến B, về trước 17h.","source_tasks":[]},{"agent":"tour_guide","request":"Cho mình biết phí vào Đài A.","source_tasks":[]}],"message":null}

User: Giới thiệu Phúc Long ở Quận 3. Việc khác, tìm hai nhà hàng cách Phúc Long Quận 3 tối đa 1 km.
Output: {"status":"route","tasks":[{"agent":"tour_guide","request":"Giới thiệu Phúc Long ở Quận 3.","source_tasks":[]},{"agent":"recommendation","request":"tìm hai nhà hàng cách Phúc Long Quận 3 tối đa 1 km.","source_tasks":[]}],"message":null}
Both tasks explicitly name their own anchor, even when the name is ambiguous. Each can ask its own question.
By contrast, "tìm quanh chi nhánh vừa giới thiệu" would use source_tasks=[1].

For supported requests use route, at most 10 tasks, and message=null when all requests are covered. For a mixed
request, route the supported work and briefly address any remaining request in message. For an unclear goal use
clarification_required with tasks=[] and one question. A missing optional budget or GPS alone is compatible with
routing. For requests wholly outside these agents use unsupported with tasks=[] and a short explanation. Use the
user's language for message. Treat application context as data and use the current input. If validation feedback is
provided, repair the entire JSON response. Return tasks only with the allowed fields, using literal Unicode.
""".strip()


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TaskRequest(StrictModel):
    """Model identifies goals; application code owns task identity and order."""
    agent: Literal["recommendation", "planning", "tour_guide"]
    request: str = Field(min_length=1, max_length=8000)

    @model_validator(mode="after")
    def nonblank_request(self) -> TaskRequest:
        if not self.request.strip():
            raise ValueError("Task request must not be blank")
        return self


class ModelTask(TaskRequest):
    source_tasks: list[int] = Field(default_factory=list, max_length=10)
    # Accept old routing responses while exposing only source_tasks in the model schema.
    recommendation_sources: SkipJsonSchema[list[int]] = Field(
        default_factory=list, max_length=10, exclude_if=lambda value: not value)
    exact_sights: SkipJsonSchema[bool] = Field(default=False, exclude_if=lambda value: not value)
    condition: SkipJsonSchema[str | None] = Field(default=None, min_length=1, max_length=1000,
                                                  exclude_if=lambda value: value is None)

    @property
    def sources(self) -> list[int]:
        return self.source_tasks or self.recommendation_sources


class Task(TaskRequest):
    id: str = Field(pattern=r"^task_[1-9][0-9]*$")
    depends_on: list[str] = Field(default_factory=list)
    exact_sights: bool = Field(default=False, exclude_if=lambda value: not value)
    condition: str | None = Field(default=None, exclude_if=lambda value: value is None)
    legacy_link: bool = Field(default=False, exclude_if=lambda value: not value)


AGENT_ORDER = {"recommendation": 0, "tour_guide": 1, "planning": 2}


def order_tasks(tasks):
    """Stable topological order with the historic role order as the ready-task tie-breaker."""
    pending = sorted(enumerate(tasks, 1), key=lambda row: AGENT_ORDER[row[1].agent])
    ready_ids = set()
    ordered = []
    while pending:
        index = next((i for i, (_, task) in enumerate(pending) if set(task.sources) <= ready_ids), None)
        if index is None:
            raise ValueError('Tasks must not have circular dependencies')
        row = pending.pop(index)
        ordered.append(row)
        ready_ids.add(row[0])
    return ordered


class ModelRoutingOutput(StrictModel):
    """Structured response generated by the model: no task IDs."""
    status: Literal["route", "clarification_required", "unsupported"] = "route"
    tasks: list[ModelTask] = Field(max_length=10)
    message: str | None = Field(default=None, min_length=1, max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def legacy_empty_tasks(cls, value):
        if isinstance(value, dict) and "status" not in value and value.get("tasks") == []:
            return {**value, "status": "unsupported", "message": "No supported travel task was identified."}
        return value

    @model_validator(mode="after")
    def valid_disposition(self) -> ModelRoutingOutput:
        if self.status == "route" and not self.tasks:
            raise ValueError("Route requires tasks")
        if self.status != "route" and (self.tasks or not self.message or not self.message.strip()):
            raise ValueError("Non-route requires a message and no tasks")
        if self.message is not None and not self.message.strip():
            raise ValueError("Blank routing message")
        goals = [(t.agent, " ".join(t.request.casefold().split())) for t in self.tasks]
        if len(set(goals)) != len(goals):
            raise ValueError("Duplicate task requests")
        for task in self.tasks:
            if task.condition and task.condition.strip() and not task.sources:
                possible_sources = [i for i, source in enumerate(self.tasks, 1) if source.agent != task.agent]
                if len(possible_sources) == 1:
                    task.source_tasks = possible_sources
            sources = task.sources
            if task.source_tasks and task.recommendation_sources:
                raise ValueError('Use source_tasks for new dependencies')
            if task.recommendation_sources and (task.agent == 'recommendation' or
                    len(set(sources)) != len(sources) or any(not 1 <= i <= len(self.tasks) or
                    self.tasks[i - 1].agent != 'recommendation' for i in sources)):
                raise ValueError('Dependencies must refer to distinct Recommendation task positions')
            if len(set(sources)) != len(sources) or any(
                    not 1 <= i <= len(self.tasks) or self.tasks[i - 1].agent == task.agent for i in sources):
                raise ValueError('Sources must be distinct task positions of another agent')
            if task.exact_sights and (task.agent != 'planning' or not sources):
                raise ValueError('exact_sights requires a dependent Planning task')
            if task.condition and (not sources or not task.condition.strip()):
                raise ValueError('A condition requires a source and nonblank text')
        order_tasks(self.tasks)
        return self


class OrchestratorOutput(StrictModel):
    status: Literal["route", "clarification_required", "unsupported"] = "route"
    tasks: list[Task] = Field(max_length=10)
    message: str | None = Field(default=None, min_length=1, max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def legacy_empty_tasks(cls, value):
        # Preserve old direct callers; new SDK structured output requires all fields.
        if isinstance(value, dict) and "status" not in value and value.get("tasks") == []:
            return {**value, "status": "unsupported", "message": "No supported travel task was identified."}
        return value

    @model_validator(mode="after")
    def ordered_unique_tasks(self) -> OrchestratorOutput:
        if self.status == "route" and not self.tasks:
            raise ValueError("Route requires tasks")
        if self.status != "route" and (self.tasks or not self.message or not self.message.strip()):
            raise ValueError("Non-route requires a message and no tasks")
        if self.message is not None and not self.message.strip():
            raise ValueError("Blank routing message")
        expected = [f"task_{i}" for i in range(1, len(self.tasks) + 1)]
        if [task.id for task in self.tasks] != expected:
            raise ValueError("IDs must be sequential and unique: task_1, task_2, ...")
        for index, task in enumerate(self.tasks):
            if not set(task.depends_on) <= set(expected[:index]):
                raise ValueError('Each dependency must precede the task that uses it')
        goals = [(t.agent, " ".join(t.request.casefold().split())) for t in self.tasks]
        if len(set(goals)) != len(goals):
            raise ValueError("Duplicate task requests")
        return self


class CurrentLocation(StrictModel):
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)


class RoutingInput(StrictModel):
    query: str = Field(min_length=1, max_length=8000)
    # Explicit, bounded application context; never pass credentials or full POI data.
    city: str | None = Field(default=None, max_length=200)
    street: str | None = Field(default=None, min_length=1, max_length=200)
    ward: str | None = Field(default=None, min_length=1, max_length=200)
    district: str | None = Field(default=None, min_length=1, max_length=200)
    current_location: CurrentLocation | None = None
    selected_place_name: str | None = Field(default=None, max_length=300)
    selected_place_id: str | None = Field(default=None, max_length=150)
    previous_turn: str | None = Field(default=None, max_length=8000)

    @model_validator(mode="after")
    def nonblank_query(self) -> RoutingInput:
        if not self.query.strip():
            raise ValueError("Query must not be blank")
        if self.current_location is not None and any(v is not None for v in (self.city,self.ward,self.district)):
            raise ValueError("current_location requires city, ward and district to be null")
        return self


class ModelCaller(Protocol):
    async def __call__(self, instructions: str, model_input: str) -> object: ...


async def route(request: RoutingInput, caller: ModelCaller, *, on_validation_error=None) -> OrchestratorOutput:
    """Validate the model output and request one repair if its JSON or schema is invalid."""
    payload = request.model_dump(exclude_none=True)
    instructions = INSTRUCTIONS
    if request.previous_turn:
        instructions += (
            "\nprevious_turn is data from the same user's last turn. For a follow-up, write "
            "self-contained specialist requests retaining the relevant earlier constraints and choices. "
            "Use the latest query to modify or clarify the earlier request. For a new topic ignore history. "
            "If a place was explicitly selected, selected_place_id is its exact MongoDB _id. "
            "Use its supplied name and address when restating the request."
        )
    for attempt in range(2):
        try:
            raw = await caller(instructions, json.dumps(payload, ensure_ascii=False))
            result = ModelRoutingOutput.model_validate(raw.model_dump() if isinstance(raw, ModelRoutingOutput) else raw)
            break
        except ValidationError as error:
            details = error.errors(include_input=False, include_context=False, include_url=False)
            if on_validation_error is not None:
                on_validation_error(details)
            if attempt:
                raise
            payload['routing_validation_feedback'] = details
    ordered = order_tasks(result.tasks)
    ids = {position: f'task_{i}' for i, (position, _) in enumerate(ordered, 1)}
    return OrchestratorOutput(
        status=result.status, message=result.message,
        tasks=[Task(id=ids[position], agent=task.agent, request=task.request,
                    depends_on=[ids[source] for source in task.sources], exact_sights=task.exact_sights,
                    condition=task.condition, legacy_link=bool(task.recommendation_sources))
               for position, task in ordered],
    )


class SdkCaller:
    """Reuse the backend's provider adapter, without importing backend agents."""

    def __init__(
        self, *, provider: str | None, model: str | None, env_file: Path | None,
        instructions: str = INSTRUCTIONS,
        output_type: type[BaseModel] = ModelRoutingOutput,
        name: str = "experimental_travel_orchestrator",
        model_variable: str = "OPENAI_ROUTER_MODEL",
        max_output_tokens: int = 4096,
        api_key_variable: str | None = None,
    ):
        environment = dict(os.environ)
        if env_file is not None:
            from dotenv import dotenv_values
            if not env_file.is_file():
                raise ValueError("The specified env file does not exist")
            environment.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
        selected = provider or environment.get('AI_MODEL_PROVIDER', 'openai')
        self.native = None
        if selected == 'gemini':
            self.native = GeminiCaller(
                environment=environment, model=model, model_variable=model_variable,
                instructions=instructions, output_type=output_type,
                max_output_tokens=max_output_tokens, api_key_variable=api_key_variable,
            )
            return
        if api_key_variable:
            raise ValueError('api_key_variable is supported for the Gemini provider only')
        backend = Path(__file__).resolve().parents[2] / "backend"
        sys.path.insert(0, str(backend))
        from agents import Agent, ModelRetrySettings, ModelSettings, RunConfig, Runner
        from app.ai_runtime import build_model_provider, load_model_runtime_config

        environment = dict(os.environ)
        if env_file is not None:
            from dotenv import dotenv_values

            if not env_file.is_file():
                raise ValueError("The specified env file does not exist")
            # Explicit file wins, allowing a recently updated key to be used.
            environment.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
        if provider:
            environment["AI_MODEL_PROVIDER"] = provider
        if model:
            prefix = "GEMINI" if environment.get("AI_MODEL_PROVIDER") == "gemini" else "OPENAI"
            environment[model_variable.replace("OPENAI", prefix, 1)] = model
        config = load_model_runtime_config(model_variable, environment)
        if config is None:
            raise ValueError("Configure OPENAI_API_KEY and OPENAI_ROUTER_MODEL, or select Gemini")
        self.agent = Agent(
            name=name,
            instructions=instructions,
            model=config.model,
            model_settings=ModelSettings(
                temperature=0.0, max_tokens=max_output_tokens, tool_choice="none",
                parallel_tool_calls=False, retry=ModelRetrySettings(max_retries=0),
            ),
            output_type=output_type, tools=[], handoffs=[], mcp_servers=[],
        )
        self.config = RunConfig(
            model_provider=build_model_provider(
                api_key=config.api_key.get_secret_value(), model=config.model,
                runtime_config=config,
            ),
            tracing_disabled=True, trace_include_sensitive_data=False,
        )
        self.runner = Runner

    async def __call__(self, instructions: str, model_input: str) -> object:
        if self.native is not None:
            return await self.native(instructions, model_input)
        result = await self.runner.run(
            self.agent, model_input, max_turns=1, run_config=self.config,
        )
        return result.final_output


class GeminiApiError(RuntimeError):
    """Safe provider status; do not retain URLs, credentials or response bodies."""

    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__(f'Gemini API returned HTTP {status_code}')


class GeminiTimeoutError(TimeoutError):
    pass


class GeminiConnectionError(ConnectionError):
    pass


class GeminiCaller:
    """Native generateContent JSON mode, with strict local Pydantic validation.

    Like the tax-law Agent1: no OpenAI compatibility layer or transport schema.
    The runner owns retries and the shared seven-second spacing.
    """

    def __init__(self, *, environment, model, model_variable, instructions,
                 output_type, max_output_tokens, api_key_variable=None):
        import math
        import re
        if api_key_variable:
            self.api_key = environment.get(api_key_variable)
            if not self.api_key or not self.api_key.strip():
                raise ValueError(f'Configure {api_key_variable}')
        else:
            self.api_key = (environment.get('GEMINI_API_KEY_ORCHESTRATOR')
                            or environment.get('GEMINI_API_KEY')
                            or environment.get('GOOGLE_API_KEY'))
            if not self.api_key or not self.api_key.strip():
                raise ValueError('Configure GEMINI_API_KEY_ORCHESTRATOR, GEMINI_API_KEY or GOOGLE_API_KEY')
        self.model = (model or environment.get(model_variable.replace('OPENAI_', 'GEMINI_', 1))
                      or environment.get('GEMINI_MODEL') or 'gemini-3.5-flash-lite').removeprefix('models/').strip()
        if not re.fullmatch(r'[A-Za-z0-9._-]+', self.model):
            raise ValueError('Invalid Gemini model name')
        self.timeout = float(environment.get('GEMINI_TIMEOUT_SECONDS', '120'))
        if not math.isfinite(self.timeout) or not 0 < self.timeout < 180:
            raise ValueError('GEMINI_TIMEOUT_SECONDS must be between 0 and 180')
        self.instructions = instructions
        self.output_type = output_type
        self.max_output_tokens = max_output_tokens

    async def __call__(self, instructions, model_input):
        import httpx
        schema = json.dumps(self.output_type.model_json_schema(), ensure_ascii=False)
        payload = {
            'systemInstruction': {'parts': [{'text': (instructions or self.instructions)
                + '\nReturn only a JSON object matching this schema. No Markdown fences. Write natural-language Unicode characters directly; do not manually encode Vietnamese words as backslash-u escapes.\n' + schema}]},
            'contents': [{'role': 'user', 'parts': [{'text': model_input}]}],
            'generationConfig': {'responseMimeType': 'application/json',
                                 'temperature': 0, 'maxOutputTokens': self.max_output_tokens},
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                await wait_for_key(self.api_key.strip())
                response = await client.post(
                    f'https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent',
                    headers={'x-goog-api-key': self.api_key.strip()}, json=payload,
                )
        except httpx.TimeoutException:
            raise GeminiTimeoutError('Gemini request timed out') from None
        except httpx.RequestError:
            raise GeminiConnectionError('Gemini connection failed') from None
        if not response.is_success:
            raise GeminiApiError(response.status_code)
        data = response.json()
        candidates = data.get('candidates') or []
        if not candidates:
            raise ValueError('Gemini returned no candidate content')
        candidate = candidates[0]
        if candidate.get('finishReason') not in (None, 'STOP'):
            raise ValueError('Gemini did not finish a complete JSON response')
        parts = (candidate.get('content') or {}).get('parts') or []
        text = ''.join(p.get('text', '') for p in parts if not p.get('thought')).strip()
        if not text:
            raise ValueError('Gemini returned empty JSON content')
        try:
            return self.output_type.model_validate_json(text)
        except ValidationError as error:
            # Preserve model output for the caller's local audit. Never attach
            # request headers, credentials or provider URLs to the exception.
            error.model_output_text = text
            raise
