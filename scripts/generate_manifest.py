import os
import re
import json
from pathlib import Path

def generate_manifest(data_dir="data", output_dir="storage/runs_hybrid"):
    data_path = Path(data_dir)
    manifest = []

    for file_path in data_path.glob("**/*.pdf"):
        # syndicate = file_path.parent.name
        # year = re.search(r"(\d{4})", file_path.stem).group(1)
        # However, for consistency with our existing classification tool, let's detect it robustly
        
        syndicate = file_path.parent.name
        match = re.search(r"(\d{4})", file_path.stem)
        if not match:
            continue
        
        year = match.group(1)
        output_root = f"{output_dir}/{syndicate}/{year}_report"
        
        manifest.append({
            "syndicate": syndicate,
            "year": int(year),
            "pdf_path": str(file_path),
            "output_root": str(output_root)
        })

    with open("jobs_manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)
    print(f"Generated manifest with {len(manifest)} jobs.")

if __name__ == "__main__":
    generate_manifest()
