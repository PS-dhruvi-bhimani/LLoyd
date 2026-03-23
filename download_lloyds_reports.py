from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests import Response, Session
from tqdm import tqdm


VALID_EXTENSIONS = (".pdf", ".xbrl", ".ixbrl", ".html")
YEAR_PATTERN = re.compile(r"\b(20\d{2}|19\d{2})\b")
DEFAULT_TIMEOUT = 30
MAX_DOWNLOAD_RETRIES = 3
DEFAULT_OUTPUT_DIR = Path("data")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/123.0.0.0 Safari/537.36"
)


def create_session() -> Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
    )
    return session


def fetch_report_links(url: str, session: Session | None = None) -> list[dict[str, str]]:
    """Fetch a syndicate page and return candidate anchor links."""
    own_session = session is None
    active_session = session or create_session()

    try:
        response = active_session.get(url, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f"Failed to fetch report page: {url}") from exc
    finally:
        if own_session:
            active_session.close()

    soup = BeautifulSoup(response.text, "html.parser")
    links: list[dict[str, str]] = []

    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href", "").strip()
        if not href:
            continue

        absolute_url = urljoin(response.url, href)
        link_text = anchor.get_text(" ", strip=True)
        links.append({"url": absolute_url, "text": link_text})

    return links


def extract_year(link: Any) -> int | None:
    """Extract a plausible report year from link text or URL."""
    if isinstance(link, dict):
        candidates = [str(link.get("text", "")), str(link.get("url", ""))]
    else:
        candidates = [str(link)]

    years: list[int] = []
    for value in candidates:
        for match in YEAR_PATTERN.findall(unquote(value)):
            year = int(match)
            if 1900 <= year <= 2100:
                years.append(year)

    return max(years) if years else None


def filter_report_links(links: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Keep only valid report links with a detectable year."""
    filtered: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for link in links:
        report_url = link["url"]
        normalized_url = report_url.lower()

        if not any(ext in normalized_url for ext in VALID_EXTENSIONS):
            continue

        year = extract_year(link)
        if year is None:
            continue

        dedupe_key = report_url.split("#", 1)[0]
        if dedupe_key in seen_urls:
            continue
        seen_urls.add(dedupe_key)

        report_type = infer_report_type(link)
        extension = infer_extension(report_url, report_type)

        filtered.append(
            {
                "url": report_url,
                "text": link.get("text", ""),
                "year": year,
                "type": report_type,
                "extension": extension,
            }
        )

    return filtered


def sort_reports_by_year(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        reports,
        key=lambda report: (
            report["year"],
            report["type"] == "ixbrl",
            report["type"] == "xbrl",
            report["url"],
        ),
        reverse=True,
    )


def download_file(url: str, save_path: Path, session: Session | None = None) -> bool:
    """Download a file with retries and a progress bar."""
    own_session = session is None
    active_session = session or create_session()
    try:
        save_path.parent.mkdir(parents=True, exist_ok=True)

        for attempt in range(1, MAX_DOWNLOAD_RETRIES + 1):
            temp_path = save_path.with_suffix(save_path.suffix + ".part")

            try:
                with active_session.get(url, stream=True, timeout=DEFAULT_TIMEOUT) as response:
                    response.raise_for_status()
                    total_bytes = get_content_length(response)
                    progress_desc = save_path.name[:40]

                    with temp_path.open("wb") as file_handle, tqdm(
                        total=total_bytes,
                        unit="B",
                        unit_scale=True,
                        unit_divisor=1024,
                        desc=progress_desc,
                        leave=False,
                    ) as progress:
                        for chunk in response.iter_content(chunk_size=8192):
                            if not chunk:
                                continue
                            file_handle.write(chunk)
                            progress.update(len(chunk))

                temp_path.replace(save_path)
                return True
            except requests.RequestException as exc:
                cleanup_partial_file(temp_path)
                print(f"Download failed for {url} (attempt {attempt}/{MAX_DOWNLOAD_RETRIES}): {exc}")
            except OSError as exc:
                cleanup_partial_file(temp_path)
                print(f"File write failed for {save_path}: {exc}")
                break

            if attempt < MAX_DOWNLOAD_RETRIES:
                time.sleep(attempt)

        return False
    finally:
        if own_session:
            active_session.close()


def download_recent_reports(
    syndicate_id: str,
    url: str,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    session: Session | None = None,
) -> list[Path]:
    """Download the five most recent reports for one syndicate."""
    print(f"Fetching reports for syndicate {syndicate_id}")

    own_session = session is None
    active_session = session or create_session()

    try:
        links = fetch_report_links(url, session=active_session)
        reports = filter_report_links(links)
        print(f"Found {len(reports)} report links")

        if not reports:
            return []

        recent_reports = select_recent_reports(sort_reports_by_year(reports), limit=5)
        print(f"Selecting {len(recent_reports)} most recent reports")

        syndicate_dir = output_dir / str(syndicate_id)
        downloaded_paths: list[Path] = []

        for report in recent_reports:
            filename = build_filename(report)
            save_path = syndicate_dir / filename

            print(f"Downloading {report['year']} report -> {filename}")
            success = download_file(report["url"], save_path, session=active_session)
            if success:
                downloaded_paths.append(save_path)
            else:
                print(f"Skipping failed report download: {report['url']}")

        return downloaded_paths
    except RuntimeError as exc:
        print(f"Unable to process syndicate {syndicate_id}: {exc}")
        return []
    finally:
        if own_session:
            active_session.close()


def infer_report_type(link: dict[str, str]) -> str:
    text = f"{link.get('text', '')} {link.get('url', '')}".lower()
    if ".ixbrl" in text or "ixbrl" in text:
        return "ixbrl"
    if ".xbrl" in text or re.search(r"\bxbrl\b", text):
        return "xbrl"
    return "report"


def infer_extension(url: str, report_type: str) -> str:
    parsed = urlparse(url)
    path = unquote(parsed.path.lower())

    for extension in (".ixbrl", ".xbrl", ".pdf", ".html"):
        if path.endswith(extension):
            return extension.lstrip(".")

    basename = Path(path).name
    _, extension = os.path.splitext(basename)
    if extension:
        return extension.lstrip(".")

    if report_type == "ixbrl":
        return "html"
    return "pdf"


def select_recent_reports(reports: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    seen_years: set[int] = set()

    for report in reports:
        if report["year"] in seen_years:
            continue
        selected.append(report)
        seen_years.add(report["year"])
        if len(selected) == limit:
            break

    return selected


def build_filename(report: dict[str, Any]) -> str:
    return f"{report['year']}_{report['type']}.{report['extension']}"


def get_content_length(response: Response) -> int | None:
    content_length = response.headers.get("Content-Length")
    if not content_length:
        return None

    try:
        return int(content_length)
    except ValueError:
        return None


def cleanup_partial_file(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def download_all_reports(
    syndicate_urls: dict[str, str],
    output_dir: Path = DEFAULT_OUTPUT_DIR,
) -> dict[str, list[Path]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, list[Path]] = {}

    with create_session() as session:
        for syndicate_id, url in syndicate_urls.items():
            results[syndicate_id] = download_recent_reports(
                syndicate_id=syndicate_id,
                url=url,
                output_dir=output_dir,
                session=session,
            )

    return results


def main() -> None:
    syndicate_urls = {
        "4444": "https://www.lloyds.com/about-lloyds/investor-relations/syndicate-reports-and-accounts/2006-4444",
        "2623": "https://www.lloyds.com/about-lloyds/investor-relations/syndicate-reports-and-accounts/2006-2623",
        "2999": "https://www.lloyds.com/about-lloyds/investor-relations/syndicate-reports-and-accounts/2006-2999",
        "2987": "https://www.lloyds.com/about-lloyds/investor-relations/syndicate-reports-and-accounts/2006-2987",
        "1084": "https://www.lloyds.com/about-lloyds/investor-relations/syndicate-reports-and-accounts/2006-1084",
    }

    results = download_all_reports(syndicate_urls)
    total_files = sum(len(paths) for paths in results.values())
    print(f"Completed downloads: {total_files} file(s)")


if __name__ == "__main__":
    main()
