from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from core.models import AuditableModel, User


class ProjectArea(AuditableModel):
    name = models.CharField(max_length=255)
    monthly_fee = models.DecimalField(max_digits=10, decimal_places=2)
    collection_radius_meters = models.PositiveIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(10), MaxValueValidator(5000)],
        help_text='Overrides the system default collection radius for this area. Empty = use the default.',
    )

    def __str__(self):
        return self.name

    @property
    def effective_collection_radius_meters(self) -> int:
        if self.collection_radius_meters:
            return self.collection_radius_meters
        from reference.models import AppSettings
        return AppSettings.load().default_collection_radius_meters


class Registration(AuditableModel):
    """
    Unified model for all registerable entities (Household, Shop, Restaurant,
    Institute, Hotel, School, Hospital, etc.).

    Instead of a separate table per type, a single `entity_type` field
    distinguishes records, making it trivial to add new types without schema
    changes.
    """

    # Allowed values live in the reference.EntityType table (managed from the
    # admin portal), so new kinds of premises need no code or schema change.
    entity_type             = models.CharField(max_length=50, default='household', db_index=True)
    owner_name              = models.CharField(max_length=255)
    owners_contact          = models.CharField(max_length=20, null=True, blank=True)
    district                = models.CharField(max_length=100)
    ward                    = models.CharField(max_length=100)
    village                 = models.CharField(max_length=100)
    house_number            = models.CharField(max_length=50, blank=True)
    postcode                = models.CharField(max_length=20, blank=True, null=True)
    waste_bin_present       = models.CharField(max_length=50)
    latitude                = models.FloatField()
    longitude               = models.FloatField()
    area                    = models.ForeignKey(ProjectArea, on_delete=models.CASCADE, related_name='registrations')
    monthly_fee_override    = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    number_of_units         = models.IntegerField(default=1)  # dwelling units for households; 1 for all others
    last_collection_status  = models.CharField(max_length=50, null=True, blank=True)
    last_collection_date    = models.DateTimeField(null=True, blank=True)

    @property
    def entity_type_label(self):
        from reference.models import EntityType
        name = EntityType.objects.filter(code=self.entity_type).values_list('name', flat=True).first()
        return name or self.entity_type.replace('_', ' ').title()

    def __str__(self):
        return f"{self.entity_type_label}: {self.owner_name} – {self.house_number}"


class CollectionRecord(AuditableModel):
    STATUS_CHOICES = (
        ('collected', 'Collected'),
        ('collected and paid', 'Collected and Paid'),
        ('missed',    'Missed'),
        ('unpaid',    'Unpaid'),
    )

    worker       = models.ForeignKey(User, on_delete=models.CASCADE, related_name='collections')
    registration = models.ForeignKey(
        Registration,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='collections',
    )
    area = models.ForeignKey(ProjectArea, on_delete=models.CASCADE, related_name='collections')

    # Explicit timestamp from the mobile device for the collection event.
    # Used to filter reports by month/year.
    timestamp        = models.DateTimeField()
    status           = models.CharField(max_length=20, choices=STATUS_CHOICES)
    amount_collected = models.DecimalField(max_digits=10, decimal_places=2, default=0.0)
    is_synced        = models.BooleanField(default=True)

    # Where the worker was when logging, and how far that was from the premises.
    # Null for records from app versions that don't send GPS.
    worker_latitude  = models.FloatField(null=True, blank=True)
    worker_longitude = models.FloatField(null=True, blank=True)
    distance_meters  = models.FloatField(null=True, blank=True)

    def __str__(self):
        entity = self.registration.owner_name if self.registration else "Unknown"
        return f"Collection for {entity} by {self.worker.username} at {self.timestamp.date()}"
