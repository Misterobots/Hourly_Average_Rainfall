# Configuration for djf_avg_hourly.py

# Input/Output Files
SITES_CSV = "sites.csv"
DEFAULT_EXCEL_OUT = "djf_hourly_output.xlsx"
ISD_CACHE_FILE = "isd-history.csv"

# Default year window if not provided via CLI
DEFAULT_START_YEAR = 2000
DEFAULT_END_YEAR = 2024

# Weather Station Search Parameters
SEARCH_RADII_KM = [25, 50, 100, 150, 250, 400]
MAX_CANDIDATES = 20

# Network Parameters
REQUESTS_TIMEOUT = 60
REQUESTS_SLEEP = 0.15
ISD_HISTORY_URL = "https://www.ncei.noaa.gov/pub/data/noaa/isd-history.csv"

# Data Validation
MIN_VALID_ROWS_PER_SITE = 48
