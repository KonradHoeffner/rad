from __future__ import annotations

# Recent climate normals for Leipzig (51.3397 N, 12.3731 E), averaged over
# 2015-2024 from the Open-Meteo ERA5 archive. Index 0 = January.
CLIMATE_LOCATION = "Leipzig"
CLIMATE_PERIOD = "2015-2024"
CLIMATE_SOURCE = "Open-Meteo ERA5 archive"

MONTHLY_TEMPERATURE_C = [
    2.2, 3.4, 5.6, 9.4, 14.4, 19.3, 20.5, 20.8, 16.4, 11.5, 6.1, 3.9,
]
MONTHLY_PRECIPITATION_MM = [
    59.1, 50.8, 49.4, 35.2, 48.8, 54.7, 53.6, 60.7, 52.0, 63.0, 51.9, 55.6,
]

# (label, first month index, last month index, background colour) — 0-based,
# inclusive. Winter is split at the year boundary so spans stay contiguous on
# a January-to-December axis.
SEASON_SPANS = [
    ("Winter", 0, 1, "#dbeafe"),
    ("Spring", 2, 4, "#dcfce7"),
    ("Summer", 5, 7, "#fef3c7"),
    ("Autumn", 8, 10, "#ffedd5"),
    ("Winter", 11, 11, "#dbeafe"),
]

MONTH_LABELS = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]
