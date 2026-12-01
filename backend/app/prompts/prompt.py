import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class Prompt:
    """A versioned prompt: everything that decides what we send the model besides the user's text.

    It is passed into FrenchAnalysisLLM (not imported as module constants), so a script
    can run two versions side by side, e.g. FrenchAnalysisLLM(client, model, FRENCH_ANALYSIS_V2).
    """

    version: str
    instructions: str
    # Must contain "{english_text}" exactly once.
    user_template: str

    def build_user_input(self, english_text: str) -> str:
        return self.user_template.format(english_text=english_text)

    @property
    def hash(self) -> str:
        """SHA-256 of the prompt text, stored on every model run.

        `version` is a label a human must remember to bump; the hash changes whenever
        the text changes, so an accidental in-place edit is detectable. (Python's
        built-in hash() would not work: it is randomized per process for strings.)
        """
        text = f"{self.instructions}\n---\n{self.user_template}"
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
