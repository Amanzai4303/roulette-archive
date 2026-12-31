from django.db import models
from django.db.models import Q, F
from django.utils import timezone


class DocValue(models.Model):
    """
    One row of Book1 or Book2: ordered pair (a, b) -> value (1..18).
    Both books stored verbatim. No self-pairs (a == b).
    """
    DOC_BOOK1 = "book1"
    DOC_BOOK2 = "book2"
    DOC_CHOICES = [
        (DOC_BOOK1, "Book 1"),
        (DOC_BOOK2, "Book 2"),
    ]

    doc = models.CharField(max_length=10, choices=DOC_CHOICES, db_index=True)
    a = models.PositiveSmallIntegerField()
    b = models.PositiveSmallIntegerField()
    value = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["doc", "a", "b"]
        unique_together = [("doc", "a", "b")]
        constraints = [
            models.CheckConstraint(condition=Q(a__gte=0, a__lte=36), name="docval_a_range"),
            models.CheckConstraint(condition=Q(b__gte=0, b__lte=36), name="docval_b_range"),
            models.CheckConstraint(condition=~Q(a=F("b")), name="docval_no_self_pair"),
            models.CheckConstraint(condition=Q(value__gte=1, value__lte=18), name="docval_value_range"),
        ]

    def __str__(self):
        return f"{self.doc}: {self.a}#{self.b} = {self.value}"


class Batch(models.Model):
    """
    A day's collection of entries. Once is_closed is set, entries may only
    be edited on the same calendar day as `date` (enforced in the service layer).
    """
    date = models.DateField(default=timezone.localdate, db_index=True)
    label = models.CharField(max_length=120, blank=True)
    is_closed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.date} {self.label}".strip()


class Entry(models.Model):
    """
    One row in a batch. Two kinds:
      PAIR: overlapping pair (a, b), both 0..36, a != b
      GAP:  placeholder for '-' in the pasted stream
    Values are NOT stored here - looked up live from DocValue.
    """
    KIND_PAIR = "pair"
    KIND_GAP = "gap"
    KIND_CHOICES = [
        (KIND_PAIR, "Pair"),
        (KIND_GAP, "Gap"),
    ]

    batch = models.ForeignKey(Batch, related_name="entries", on_delete=models.CASCADE)
    position = models.PositiveIntegerField()
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    a = models.PositiveSmallIntegerField(null=True, blank=True)
    b = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["position"]
        indexes = [models.Index(fields=["batch", "position"])]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(kind="pair")
                    & Q(a__isnull=False) & Q(b__isnull=False)
                    & Q(a__gte=0) & Q(a__lte=36)
                    & Q(b__gte=0) & Q(b__lte=36)
                    & ~Q(a=F("b"))
                ) | (
                    Q(kind="gap")
                    & Q(a__isnull=True) & Q(b__isnull=True)
                ),
                name="entry_kind_consistency",
            ),
        ]

    def __str__(self):
        if self.kind == self.KIND_GAP:
            return f"[{self.position}] -"
        return f"[{self.position}] {self.a}#{self.b}"
