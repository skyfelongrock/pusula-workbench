"""A tiny offline reading tracker used by the synthetic demo."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ReadingGoal:
    target_pages: int
    pages_read: int = 0

    def __post_init__(self):
        if type(self.target_pages) is not int or self.target_pages < 1:
            raise ValueError("A reading goal needs a positive whole-page target")
        if type(self.pages_read) is not int or self.pages_read < 0:
            raise ValueError("Pages read must be a nonnegative whole number")

    @property
    def pages_remaining(self):
        return max(0, self.target_pages - self.pages_read)

    def record_session(self, pages):
        if type(pages) is not int or pages < 1:
            raise ValueError("A session must record a positive whole number of pages")
        return ReadingGoal(self.target_pages, self.pages_read + pages)
