from abc import ABC, abstractmethod
from typing import List, Dict, Any


class INewsFetcher(ABC):
    @abstractmethod
    async def fetch(self, query: str) -> List[Dict[str, str]]:
        pass


class IAIService(ABC):
    @abstractmethod
    async def analyze_relevance(
        self, hypothesis: str, article: Dict[str, str]
    ) -> Dict[str, Any]:
        pass


class INotifier(ABC):
    @abstractmethod
    async def send_slack_notification(
        self, article: Dict[str, Any], relevance: Dict[str, Any], monitor_name: str
    ) -> None:
        pass
