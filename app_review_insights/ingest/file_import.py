import csv
import logging
from typing import Iterator, Dict, Any

logger = logging.getLogger(__name__)

class FileImporter:
    @staticmethod
    def read_csv_stream(file_path: str, required_cols: list[str] = None) -> Iterator[Dict[str, Any]]:
        """
        Reads a CSV file line by line and yields each row as a dictionary.
        This supports large exports by streaming instead of loading all into memory.
        """
        try:
            with open(file_path, mode='r', encoding='utf-8-sig') as f:
                reader = csv.DictReader(f)
                
                # Check for required columns if specified
                if required_cols and reader.fieldnames:
                    missing = [col for col in required_cols if col not in reader.fieldnames]
                    if missing:
                        raise ValueError(f"CSV missing required columns: {missing}")
                
                for row_num, row in enumerate(reader, start=2): # 1 is header
                    yield row
        except Exception as e:
            if isinstance(e, ValueError):
                raise
            logger.error(f"Failed to read CSV at {file_path}: {e}")
            raise
