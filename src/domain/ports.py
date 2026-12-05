from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.domain.prompts import PromptConfig


@dataclass(frozen=True)
class AnalysisResult:
    score: int
    reasoning: str
    notify: bool
    parse_ok: bool
    raw_response: str
    thinking_content: str
    rendered_prompt_hash: str
    model_name: str
    temperature: float
    top_p: float
    latency_ms: int
    error_message: Optional[str] = None

    def to_summary_dict(self) -> Dict[str, Any]:
        return {
            "score": self.score,
            "reasoning": self.reasoning,
            "notify": self.notify,
        }


class INewsFetcher(ABC):
    @abstractmethod
    async def fetch(
        self, query: str, since: Optional[datetime] = None
    ) -> List[Dict[str, str]]:
        pass


class IAIService(ABC):
    @abstractmethod
    async def analyze_relevance(
        self, hypothesis: str, article: Dict[str, str]
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def analyze_relevance_detailed(
        self,
        hypothesis: str,
        article: Dict[str, str],
        *,
        prompt_config: Optional[PromptConfig] = None,
        min_score: int = 7,
    ) -> AnalysisResult:
        pass


class INotifier(ABC):
    @abstractmethod
    async def send_slack_notification(
        self, article: Dict[str, Any], relevance: Dict[str, Any], monitor_name: str
    ) -> bool:
        pass
