"""The only module that talks to OpenAI.

Everything OpenAI-specific (client, request format, error classes, usage
fields) stays in this file. The rest of the app depends only on
`FrenchAnalysisLLM.analyze()` and the exceptions defined here, so changing the
model (via OPENAI_MODEL) or swapping providers later only touches this file.
The prompt is passed in, so the same class can run any prompt version.
"""

import logging
from dataclasses import dataclass

import openai
from pydantic import ValidationError

from app.prompts.prompt import Prompt
from app.schemas.analysis import AnalysisResult

logger = logging.getLogger(__name__)


class LLMServiceError(Exception):
    """Base class. `error_type` is the short code stored in model_runs.error_type.

    Token counts are set when the provider billed us before the failure
    (e.g. it answered but with no usable output), so failed runs still count toward cost.
    """

    error_type = "llm_error"

    def __init__(self, message: str, *, input_tokens: int | None = None, output_tokens: int | None = None) -> None:
        super().__init__(message)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class LLMProviderError(LLMServiceError):
    """The API call itself failed: network problem, timeout, bad key, rate limit, 5xx..."""

    error_type = "llm_provider_error"


class LLMOutputValidationError(LLMServiceError):
    """The API answered, but not with a valid AnalysisResult (or it refused)."""

    error_type = "llm_invalid_output"


@dataclass(frozen=True)
class LLMAnalysis:
    result: AnalysisResult
    # None if the provider did not report usage. We never invent numbers.
    input_tokens: int | None
    output_tokens: int | None


class FrenchAnalysisLLM:
    def __init__(self, client: openai.OpenAI, model_name: str, prompt: Prompt) -> None:
        self._client = client
        self.model_name = model_name
        self.prompt = prompt

    def analyze(self, english_text: str) -> LLMAnalysis:
        try:
            # responses.parse() converts AnalysisResult into a strict JSON schema,
            # asks the model to follow it, and validates the reply with Pydantic.
            response = self._client.responses.parse(
                model=self.model_name,
                instructions=self.prompt.instructions,
                input=self.prompt.build_user_input(english_text),
                text_format=AnalysisResult,
            )
        except ValidationError as exc:
            # Reply was not valid JSON for our schema (e.g. truncated output).
            # The SDK raises before handing us the response, so usage is unknown here.
            logger.warning("LLM output failed schema validation: %d error(s)", exc.error_count())
            raise LLMOutputValidationError("LLM output did not match the schema") from exc
        except openai.APIError as exc:
            # Log the class name and status only: never the request (it carries the API key header).
            logger.error("OpenAI API call failed: %s (status=%s)", type(exc).__name__, getattr(exc, "status_code", None))
            raise LLMProviderError("OpenAI API call failed") from exc

        usage = response.usage
        input_tokens = usage.input_tokens if usage else None
        output_tokens = usage.output_tokens if usage else None

        result = response.output_parsed
        if result is None:
            # No parsed output usually means the model refused or the response was incomplete.
            # We were still billed for these tokens, so pass them along.
            logger.warning("LLM returned no structured output (status=%s)", response.status)
            raise LLMOutputValidationError(
                "LLM returned no structured output", input_tokens=input_tokens, output_tokens=output_tokens
            )

        return LLMAnalysis(result=result, input_tokens=input_tokens, output_tokens=output_tokens)
