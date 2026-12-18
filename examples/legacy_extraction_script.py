"""
This module is the Bank of Portugal BPstat API data extraction script (type-safe version).
Series IDs: 88900, 88899, 88878, 88877.

"""

import json  # For saving the raw debug payload
import pathlib  # For the debug file path
import traceback  # For printing a failure's traceback
from typing import Any, cast  # For loose JSON types and casts

import pandas as pd  # For the DataFrames the script builds
import requests  # For the HTTP requests to BPstat

# Configuration
BPSTAT_API_URL: str = "https://bpstat.bportugal.pt/data/v1"
SERIES_IDS: list[int] = [88900, 88899, 88878, 88877]


def parse_jsonstat(
    data: dict[str, Any],
    series_id: int | None = None,
    series_label: str | None = None,
) -> pd.DataFrame:
    """
    This function parses JSON-stat format to pandas DataFrame with full type annotations.

    Parameters:
    -----------
    data : Dict[str, Any]
        JSON-stat formatted data from API
    series_id : Optional[int]
        Series identifier
    series_label : Optional[str]
        Human-readable series label

    Returns:
    --------
    pd.DataFrame
        Parsed observations as DataFrame

    Economic intuition:
    JSON-stat efficiently encodes statistical data by:
    - Storing values in a flat array
    - Using dimension indices to map values to their categories
    - Minimizing redundancy in data transmission
    """
    try:
        if "value" not in data:
            return pd.DataFrame()

        values: list[float | None] = cast("list[float | None]", data["value"])
        dimensions: dict[str, Any] = cast("dict[str, Any]", data.get("dimension", {}))
        sizes: list[int] = cast("list[int]", data.get("size", []))

        # Debug information

        rows: list[dict[str, Any]] = []

        # Get dimension information
        dim_names: list[str] = list(dimensions.keys()) if dimensions else []

        # Build dimension mappings
        dim_mappings: dict[str, dict[int, str]] = {}

        for dim_name in dim_names:
            dim_info: dict[str, Any] = dimensions[dim_name]
            if isinstance(dim_info, dict) and "category" in dim_info:
                category: Any = dim_info["category"]
                if isinstance(category, dict):
                    indices: dict[str, int] | list[str] = category.get("index", {})
                    labels: dict[str, str] | list[str] = category.get("label", {})

                    # Create mapping from index to label
                    dim_map: dict[int, str] = {}

                    if isinstance(indices, dict):
                        for cat_id, idx in indices.items():
                            if isinstance(labels, dict):
                                dim_map[idx] = labels.get(cat_id, cat_id)
                            else:
                                dim_map[idx] = cat_id
                    elif isinstance(indices, list):
                        for idx, cat_id in enumerate(indices):
                            if isinstance(labels, dict):
                                dim_map[idx] = labels.get(cat_id, cat_id)
                            else:
                                dim_map[idx] = (
                                    cat_id if isinstance(cat_id, str) else str(cat_id)
                                )

                    dim_mappings[dim_name] = dim_map

        # Parse each value with its dimensions
        for i, value in enumerate(values):
            if value is not None:  # Skip null values
                row: dict[str, Any] = {"value": value, "observation_index": i}

                if series_id is not None:
                    row["series_id"] = series_id
                if series_label is not None:
                    row["series_label"] = series_label

                # Calculate dimension values for this observation
                if sizes and dim_names:
                    temp_idx: int = i
                    for j in range(len(dim_names) - 1, -1, -1):
                        if j < len(sizes):
                            dim_name = dim_names[j]
                            dim_size = sizes[j]

                            if dim_size > 0:
                                dim_idx: int = temp_idx % dim_size
                                temp_idx = temp_idx // dim_size

                                # Get label for this dimension index
                                if dim_name in dim_mappings:
                                    dim_value: str = dim_mappings[dim_name].get(
                                        dim_idx, f"Index_{dim_idx}"
                                    )
                                else:
                                    dim_value = f"Index_{dim_idx}"

                                row[dim_name] = dim_value

                rows.append(row)

        if not rows:
            return pd.DataFrame()

        df: pd.DataFrame = pd.DataFrame(rows)

        # Rename common dimension names for consistency
        rename_map: dict[str, str] = {
            "reference_date": "Date",
            "REF_DATE": "Date",
            "TIME_PERIOD": "Date",
            "time": "Date",
        }

        for old_name, new_name in rename_map.items():
            if old_name in df.columns:
                df = df.rename(columns={old_name: new_name})
                break

        # Try to convert Date to datetime
        if "Date" in df.columns:
            try:
                df["Date"] = pd.to_datetime(df["Date"])
                df = df.sort_values("Date")
            except Exception:
                pass

        return df

    except Exception:
        traceback.print_exc()
        return pd.DataFrame()


def debug_response_structure(data: Any) -> None:
    """
    This function prints the response structure, to help debugging.

    Parameters:
    -----------
    data : Any
        Response data from API
    """
    if isinstance(data, dict):
        if "dimension" in data:
            dims = data["dimension"]
            isinstance(dims, dict)
        if "value" in data:
            values = data["value"]
            isinstance(values, list)
    elif isinstance(data, list):
        pass


def get_series_metadata(series_ids: list[int]) -> list[dict[str, Any]]:
    """
    This function fetches metadata for specified series.

    Parameters:
    -----------
    series_ids : List[int]
        List of series IDs to fetch

    Returns:
    --------
    List[Dict[str, Any]]
        List of series metadata dictionaries
    """
    series_ids_str: str = ",".join(map(str, series_ids))
    metadata_url: str = f"{BPSTAT_API_URL}/series/?lang=EN&series_ids={series_ids_str}"

    response: requests.Response = requests.get(metadata_url)
    response.raise_for_status()

    series_info_list: list[dict[str, Any]] = response.json()
    return series_info_list


def fetch_series_observations(series_info: dict[str, Any]) -> pd.DataFrame | None:
    """
    This function fetches observations for a single series.

    Parameters:
    -----------
    series_info : Dict[str, Any]
        Series metadata containing domain_ids and dataset_id

    Returns:
    --------
    Optional[pd.DataFrame]
        DataFrame with observations or None if failed
    """
    series_id: int = series_info["id"]
    domain_ids: list[int] = series_info["domain_ids"]
    dataset_id: str = series_info["dataset_id"]

    if not domain_ids:
        return None

    domain_id: int = domain_ids[0]  # Use first domain

    # Construct URL for observations
    obs_url: str = (
        f"{BPSTAT_API_URL}/domains/{domain_id}/datasets/{dataset_id}/"
        f"?lang=EN&series_ids={series_id}"
    )

    try:
        obs_response: requests.Response = requests.get(obs_url)
        obs_response.raise_for_status()
        jsonstat_data: dict[str, Any] = obs_response.json()

        # Debug the response structure
        debug_response_structure(jsonstat_data)

        # Save raw response for debugging
        debug_file: str = f"debug_response_{series_id}.json"
        with pathlib.Path(debug_file).open("w", encoding="utf-8") as f:
            json.dump(jsonstat_data, f, indent=2, ensure_ascii=False)

        # Parse JSON-stat format
        df: pd.DataFrame = parse_jsonstat(
            jsonstat_data, series_id, series_info.get("label", "")
        )

        if not df.empty:
            # Save individual series
            csv_file: str = f"series_{series_id}.csv"
            df.to_csv(csv_file, index=False)
            return df
        return None

    except requests.exceptions.HTTPError:
        "obs_response" in locals()
        return None
    except Exception:
        traceback.print_exc()
        return None


def create_summary_statistics(combined_df: pd.DataFrame) -> None:
    """
    This function creates and displays summary statistics for extracted data.

    Parameters:
    -----------
    combined_df : pd.DataFrame
        Combined DataFrame with all series data
    """
    if "series_id" in combined_df.columns and "value" in combined_df.columns:
        series_ids: list[int] = combined_df["series_id"].unique().tolist()

        for sid in series_ids:
            series_data: pd.DataFrame = combined_df[combined_df["series_id"] == sid]
            values: pd.Series = series_data["value"]

            # Economic indicators
            if len(values) > 1:
                values.pct_change()


def extract_bpstat_series() -> None:
    """
    This function extracts the series data from the BPstat API.

    This function orchestrates the entire extraction process:
    1. Fetches series metadata
    2. Retrieves observations for each series
    3. Saves individual and combined results
    4. Generates summary statistics
    """
    # Step 1: Get series metadata

    try:
        series_info_list: list[dict[str, Any]] = get_series_metadata(SERIES_IDS)

        if not series_info_list:
            return

        # Display series information
        for info in series_info_list:
            desc: str = info.get("description", "N/A")
            if len(desc) > 100:
                desc = desc[:100] + "..."

        # Step 2: Fetch observations for each series

        all_data: list[pd.DataFrame] = []

        for series_info in series_info_list:
            df: pd.DataFrame | None = fetch_series_observations(series_info)
            if df is not None and not df.empty:
                all_data.append(df)

        # Step 3: Save combined results
        if all_data:
            # Combine all data
            combined_df: pd.DataFrame = pd.concat(all_data, ignore_index=True)

            # Save to CSV
            output_file: str = "bpstat_series_data.csv"
            combined_df.to_csv(output_file, index=False)

            # Display summary

            if "Date" in combined_df.columns:
                combined_df["Date"]

            # Create summary statistics
            create_summary_statistics(combined_df)

    except requests.exceptions.RequestException:
        pass
    except Exception:
        traceback.print_exc()


def main() -> None:
    """This function is the entry point for the script."""
    extract_bpstat_series()


if __name__ == "__main__":
    main()
