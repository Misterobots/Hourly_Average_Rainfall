# Hourly Average Rainfall

This project calculates the average hourly temperatures for the winter months (December, January, February) over a specified range of years. It fetches data from the NOAA ISD (Integrated Surface Database), finds the nearest weather station to a list of sites provided in a `sites.csv` file, and then generates an Excel workbook with the results.

## Installation

1. Clone the repository:
   ```
   git clone <repository-url>
   ```
2. Install the required dependencies:
   ```
   pip install -r requirements.txt
   ```

## Usage

1. Create a `sites.csv` file in the root directory with the following columns:
   - `Site`: The name of the site.
   - `Lat`: The latitude of the site.
   - `Lon`: The longitude of the site.
2. Run the script:
   ```
   python main.py --years-start 2015 --years-end 2020
   ```

This will generate an Excel file named `djf_hourly_output.xlsx` with the average hourly temperatures for the specified years.
