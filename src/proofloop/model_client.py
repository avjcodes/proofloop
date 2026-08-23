"""Model client abstraction so tests can substitute a deterministic stub for the live API."""

from __future__ import annotations

from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from proofloop.models import describe_validation_error

DEFAULT_MODEL = "claude-opus-5"
DEFAULT_EFFORT = "medium"
DEFAULT_MAX_TOKENS = 4096

class ModelError(RuntimeError):
    """The model call failed, or returned something that did not validate."""


class ModelUsage(BaseModel):
    """Token counts as reported by the model. Never estimated with another tokenizer."""

    input_tokens: int = 0
    output_tokens: int = 0


class StructuredResponse(BaseModel):
    """A validated structured result plus the usage the call reported."""

    data: dict[str, Any]
    usage: ModelUsage


class ModelClient(Protocol):
    """The only model surface the three lanes are allowed to touch.

    One method. Every lane asks the model to fill in one schema, and gets back raw
    fields plus usage. The caller validates. Anthropic response objects stop here.
    """

    model: str

    def structured(
        self,
        *,
        system: str,
        user: str,
        tool_name: str,
        tool_description: str,
        schema: dict[str, Any],
        timeout: float | None = None,
    ) -> StructuredResponse: ...


def validate_as[T: BaseModel](response: StructuredResponse, output_model: type[T]) -> T:
    """Validate model supplied fields against the expected schema, or raise ModelError."""
    try:
        return output_model.model_validate(response.data)
    except ValidationError as exc:
        raise ModelError(
            f"model output did not match {output_model.__name__}: "
            f"{describe_validation_error(exc)}"
        ) from exc


class AnthropicModelClient:
    """Requests structured output through the Anthropic tool use mechanism.

    The model is given exactly one tool and told to call it. The tool arguments are the
    structured result. Nothing here parses free-form text.
    """

    def __init__(
        self,
        *,
        model: str = DEFAULT_MODEL,
        effort: str = DEFAULT_EFFORT,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        client: Any = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        if client is None:
            import anthropic

            # The key is read from ANTHROPIC_API_KEY by the SDK. It is never held here.
            client = anthropic.Anthropic()
        self._client = client

    def structured(
        self,
        *,
        system: str,
        user: str,
        tool_name: str,
        tool_description: str,
        schema: dict[str, Any],
        timeout: float | None = None,
    ) -> StructuredResponse:
        client = self._client if timeout is None else self._client.with_options(timeout=timeout)
        try:
            response = client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": self.effort},
                tools=[
                    {
                        "name": tool_name,
                        "description": tool_description,
                        "input_schema": schema,
                    }
                ],
                tool_choice={
                    "type": "tool",
                    "name": tool_name,
                    "disable_parallel_tool_use": True,
                },
            )
        except Exception as exc:  # noqa: BLE001
            # The message is deliberately short. Provider exceptions can carry request
            # bodies, and request bodies can carry credentials.
            raise ModelError(f"model request failed: {type(exc).__name__}") from None

        blocks = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
        if len(blocks) != 1 or blocks[0].name != tool_name:
            raise ModelError(f"expected exactly one {tool_name} call, got {len(blocks)}")

        return StructuredResponse(
            data=dict(blocks[0].input),
            usage=ModelUsage(
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
            ),
        )
