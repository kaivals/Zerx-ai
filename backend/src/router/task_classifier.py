"""
Lightweight heuristic task classifier.
No LLM call — runs entirely on string matching.
"""
from enum import Enum
from dataclasses import dataclass


class TaskType(str, Enum):
    GENERAL_CONVERSATION = "general_conversation"
    COMPLEX_REASONING     = "complex_reasoning"
    CODING                = "coding"
    DEBUGGING             = "debugging"
    WEB_RESEARCH          = "web_research"
    MATHEMATICS           = "mathematics"
    SUMMARIZATION         = "summarization"
    DOCUMENT_ANALYSIS     = "document_analysis"
    VISION                = "vision"
    TOOL_CALLING          = "tool_calling"
    MULTIMODAL            = "multimodal"


# Required capabilities per task type
TASK_CAPABILITIES: dict[TaskType, list[str]] = {
    TaskType.GENERAL_CONVERSATION: ["general"],
    TaskType.COMPLEX_REASONING:    ["reasoning"],
    TaskType.CODING:               ["coding"],
    TaskType.DEBUGGING:            ["coding"],
    TaskType.WEB_RESEARCH:         ["general"],
    TaskType.MATHEMATICS:          ["reasoning"],
    TaskType.SUMMARIZATION:        ["general"],
    TaskType.DOCUMENT_ANALYSIS:    ["general"],
    TaskType.VISION:               ["vision"],
    TaskType.TOOL_CALLING:         ["tool_calling"],
    TaskType.MULTIMODAL:           ["multimodal"],
}

# Output token budgets per task type
TASK_OUTPUT_BUDGETS: dict[TaskType, int] = {
    TaskType.GENERAL_CONVERSATION: 1024,
    TaskType.COMPLEX_REASONING:    4096,
    TaskType.CODING:               4096,
    TaskType.DEBUGGING:            2048,
    TaskType.WEB_RESEARCH:         2048,
    TaskType.MATHEMATICS:          2048,
    TaskType.SUMMARIZATION:        1024,
    TaskType.DOCUMENT_ANALYSIS:    2048,
    TaskType.VISION:               1024,
    TaskType.TOOL_CALLING:         2048,
    TaskType.MULTIMODAL:           2048,
}


@dataclass
class ClassificationResult:
    task_type: TaskType
    required_capabilities: list[str]
    output_budget: int
    has_image: bool = False
    has_file: bool = False


def classify(messages: list[dict], attachments: list[dict] | None = None) -> ClassificationResult:
    """
    Classify the user's intent from the latest message.
    messages: list of {"role": str, "content": str}
    attachments: list of {"type": "image"|"file", ...}
    """
    attachments = attachments or []
    has_image = any(a.get("type") == "image" for a in attachments)
    has_file  = any(a.get("type") == "file"  for a in attachments)

    if has_image and not has_file:
        task = TaskType.VISION
        return _result(task, has_image, has_file)

    if has_file or has_image:
        task = TaskType.DOCUMENT_ANALYSIS
        return _result(task, has_image, has_file)

    # Get last user message text
    user_msgs = [m for m in messages if m.get("role") == "user"]
    if not user_msgs:
        return _result(TaskType.GENERAL_CONVERSATION, has_image, has_file)

    text = user_msgs[-1].get("content", "")
    t = text.lower()

    # Code signals
    code_markers = ["```", "def ", "function ", "class ", "import ", "export ",
                    "const ", "let ", "var ", "=>", "async ", "await ",
                    "print(", "console.log", "return "]
    debug_words  = ["error", "bug", "fix", "debug", "wrong", "not working",
                    "exception", "traceback", "TypeError", "undefined", "null"]
    has_code = any(m in text for m in code_markers)
    has_debug = any(w in t for w in debug_words)

    if has_code and has_debug:
        return _result(TaskType.DEBUGGING, has_image, has_file)
    if has_code:
        return _result(TaskType.CODING, has_image, has_file)

    # Math
    math_signals = ["solve ", "calculate ", "integral", "derivative", "proof",
                    "equation", "probability", "matrix", "vector", "√", "∫", "∑",
                    "how many ", "what is the value", "compute "]
    if any(s in t for s in math_signals):
        return _result(TaskType.MATHEMATICS, has_image, has_file)

    # Web research
    web_signals = ["latest ", "current ", "today ", "this week", "this year",
                   "news about", "recent ", "right now", "search for",
                   "look up", "find out", "what happened", "as of 20"]
    if any(s in t for s in web_signals):
        return _result(TaskType.WEB_RESEARCH, has_image, has_file)

    # Summarization
    summ_signals = ["summarize", "summary", "tldr", "briefly explain",
                    "in short", "condense", "give me a brief"]
    if any(s in t for s in summ_signals):
        return _result(TaskType.SUMMARIZATION, has_image, has_file)

    # Complex reasoning
    reasoning_signals = ["explain why", "analyze ", "compare ", "evaluate ",
                         "step by step", "think through", "pros and cons",
                         "philosophy", "argue ", "reasoning", "logically"]
    if any(s in t for s in reasoning_signals):
        return _result(TaskType.COMPLEX_REASONING, has_image, has_file)

    return _result(TaskType.GENERAL_CONVERSATION, has_image, has_file)


def _result(task: TaskType, has_image: bool, has_file: bool) -> ClassificationResult:
    return ClassificationResult(
        task_type=task,
        required_capabilities=TASK_CAPABILITIES[task] + (["vision"] if has_image and task != TaskType.VISION else []),
        output_budget=TASK_OUTPUT_BUDGETS[task],
        has_image=has_image,
        has_file=has_file,
    )
