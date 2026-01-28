"""
Trafficking Sheet Generation Service - Hybrid Method

Uses Andre's Python logic as primary method.
Falls back to Gemini AI for non-standard formats.

Matches template: Trafficking Sheet - TS_0212_024304.xls

Supports Gemini API key from:
1. GOOGLE_API_KEY or GEMINI_API_KEY environment variables
2. Secret Manager: 'gemini-api-key' secret
"""
import logging
import os
import pandas as pd
import numpy as np
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

logger = logging.getLogger(__name__)


def _get_secret(secret_id: str) -> Optional[str]:
    """Helper to get secret from Secret Manager."""
    try:
        from src.utils.secret_manager import get_secret
        return get_secret(secret_id)
    except Exception as e:
        logger.debug(f"Could not load secret {secret_id}: {e}")
        return None


class TraffickingSheetGenerator:
    """
    Generates formatted Trafficking Sheets from Line Items + Tags files.
    
    Hybrid approach:
    1. Primary: Deterministic Python logic (Andre's code)
    2. Fallback: Gemini AI for non-standard formats
    
    Rules (from Andre):
    - No merged cells
    - No blank rows between data
    - Dates as M/D/YY (no leading zeros, 2-digit year)
    - Empty cells = blank (not NaN)
    - Duplicate rows for multiple creatives
    - Keep columns A-C filled
    - Match template column order exactly (23 columns)
    """
    
    # Template column order (must match exactly)
    TEMPLATE_COLUMNS = [
        'Start Date',                    # 0 (A)
        'End Date',                      # 1 (B)
        'Operative ID#',                 # 2 (C)
        'Line Name',                     # 3 (D)
        'Product Name',                  # 4 (E)
        'Billable Third-Party Server',   # 5 (F)
        'Creative Start',                # 6 (G)
        'Creative End',                  # 7 (H)
        'Platform',                      # 8 (I)
        'Video Length',                  # 9 (J)
        'Creative Size (Display)',       # 10 (K)
        'Creative Weighting',            # 11 (L)
        'Special Instructions for CM',   # 12 (M)
        'Placement ID',                  # 13 (N) - 3rd Party
        'Placement Name',                # 14 (O) - 3rd Party
        'Placement ID.1',                # 15 (P) - Tracking
        'Placement Name.1',              # 16 (Q) - Tracking
        'ISCI Codes',                    # 17 (R)
        'Click URL',                     # 18 (S)
        'File Names (.MOV/MP4, Statics, Skybox)',  # 19 (T)
        'Download Links',                # 20 (U)
        'Operative Notes',               # 21 (V)
        '#',                             # 22 (W)
    ]
    
    # Standard column names to detect
    STANDARD_VTS_COLUMNS = [
        'Start Date', 'End Date', 'Operative ID', 'Operative ID#',
        'Line Name', 'Product Name', 'Placement ID', 'Placement Name'
    ]
    
    STANDARD_TAGS_COLUMNS = [
        'Placement ID', 'Placement Name', 'Placement Tag', 'Site', 'Size'
    ]
    
    def __init__(self, config: Dict = None):
        self.config = config or {}
        self.gemini_model = None
        logger.info("Initializing Trafficking Sheet Generator (Hybrid)")
    
    def _init_gemini(self):
        """Initialize Gemini model for fallback processing."""
        if self.gemini_model:
            return
        
        # Priority 1: Try Vertex AI Gemini (no API key needed when running on GCP)
        try:
            import vertexai
            from vertexai.generative_models import GenerativeModel
            
            # Initialize Vertex AI with project from environment
            project_id = os.getenv('GOOGLE_CLOUD_PROJECT', 'beckett-app')
            location = os.getenv('GOOGLE_CLOUD_LOCATION', 'us-central1')
            
            vertexai.init(project=project_id, location=location)
            self.gemini_model = GenerativeModel('gemini-1.5-flash')
            self._gemini_type = 'vertex'
            logger.info("Gemini initialized via Vertex AI (no API key needed)")
            return
        except Exception as e:
            logger.debug(f"Vertex AI Gemini not available: {e}")
        
        # Priority 2: Try google-generativeai with API key
        try:
            import google.generativeai as genai
            
            api_key = (
                os.getenv('GOOGLE_API_KEY') or 
                os.getenv('GEMINI_API_KEY') or
                _get_secret('gemini-api-key')
            )
            
            if api_key:
                genai.configure(api_key=api_key)
                self.gemini_model = genai.GenerativeModel('gemini-pro')
                self._gemini_type = 'api'
                logger.info("Gemini initialized via API key")
                return
        except ImportError:
            pass
        except Exception as e:
            logger.debug(f"Gemini API not available: {e}")
        
        logger.warning("Gemini not available (neither Vertex AI nor API key)")
    
    def generate(self, input_file: str, output_file: str = None) -> str:
        """
        Generate trafficking sheet from input file.
        
        Args:
            input_file: Path to Line Items + Tags Excel file
            output_file: Output path (auto-generated if None)
            
        Returns:
            Path to generated trafficking sheet
        """
        logger.info(f"Generating trafficking sheet from: {input_file}")
        
        # If caller didn't specify an output path, use required naming convention:
        # Trafficking_Sheet_<OperativeID>.xlsx (fallback to base filename if Operative ID not found)
        if not output_file:
            operative_id = self.extract_operative_id(input_file)
            if operative_id:
                output_file = f"Trafficking_Sheet_{operative_id}.xlsx"
            else:
                base_name = os.path.splitext(os.path.basename(input_file))[0]
                output_file = f"Trafficking_Sheet_{base_name}.xlsx"
        
        try:
            # Detect file structure
            structure = self._detect_file_structure(input_file)
            
            if structure['is_standard']:
                # Use deterministic Python method
                logger.info("Using standard Python processing")
                return self._generate_standard(input_file, output_file, structure)
            else:
                # Use Gemini fallback
                logger.info("Non-standard format detected, using Gemini fallback")
                return self._generate_with_gemini(input_file, output_file, structure)
                
        except Exception as e:
            logger.error(f"Failed to generate trafficking sheet: {e}")
            raise
    
    def _detect_file_structure(self, input_file: str) -> Dict:
        """
        Detect the structure of input file.
            
        Returns:
            Dict with structure info and whether it's standard format
        """
        logger.info("Detecting file structure...")
        
        structure = {
            'is_standard': False,
            'sheet_names': [],
            'vts_sheet': None,
            'vts_header_row': None,
            'tags_sheet': None,
            'tags_header_row': None,
            'metadata_rows': 0
        }
        
        try:
            xl = pd.ExcelFile(input_file)
            structure['sheet_names'] = xl.sheet_names
            
            # Check for standard 2-sheet format
            if len(xl.sheet_names) >= 2:
                # First sheet is usually VTS/Export Layout
                vts_sheet = xl.sheet_names[0]
                tags_sheet = xl.sheet_names[1]
                
                # Detect VTS header row (look for 'Start Date' or 'Operative ID')
                vts_header_row = self._find_header_row(input_file, vts_sheet, 
                    ['Start Date', 'Operative ID', 'Operative ID#'])
                
                # Detect Tags header row (look for 'Placement ID')
                tags_header_row = self._find_header_row(input_file, tags_sheet,
                    ['Placement ID', 'SLI'])
                
                if vts_header_row is not None and tags_header_row is not None:
                    structure['is_standard'] = True
                    structure['vts_sheet'] = vts_sheet
                    structure['vts_header_row'] = vts_header_row
                    structure['tags_sheet'] = tags_sheet
                    structure['tags_header_row'] = tags_header_row
                    structure['metadata_rows'] = vts_header_row
                    
            logger.info(f"Structure detected: {structure}")
            return structure
            
        except Exception as e:
            logger.error(f"Error detecting structure: {e}")
            return structure
    
    def _find_header_row(self, file_path: str, sheet_name: str, 
                         search_terms: List[str], max_rows: int = 30) -> Optional[int]:
        """Find the row containing header columns (actual data headers, not metadata labels)."""
        try:
            df = pd.read_excel(file_path, sheet_name=sheet_name, header=None, nrows=max_rows)
            
            for idx, row in df.iterrows():
                row_values = [str(v).strip() for v in row.values if pd.notna(v)]
                
                # Skip rows with only 1-2 values (likely metadata labels like "Operative ID:")
                if len(row_values) < 3:
                    continue
                
                # Look for header row with multiple matching terms
                matches = 0
                for term in search_terms:
                    # Check if term matches as column header (exact or contained)
                    for v in row_values:
                        if term.lower() == v.lower() or (term.lower() in v.lower() and len(v) < 50):
                            matches += 1
                            break
                
                # Header row should have at least one match and multiple columns
                if matches >= 1 and len(row_values) >= 5:
                    return idx
            
            return None
        except Exception as e:
            logger.error(f"Error finding header row: {e}")
            return None
    
    def _generate_standard(self, input_file: str, output_file: str, 
                          structure: Dict) -> str:
        """
        Generate using standard Python logic (Andre's method).
        Output matches template exactly.
        """
        logger.info("Processing with standard method...")
        
        vts_header_row = structure['vts_header_row']
        tags_header_row = structure['tags_header_row']
        
        # Load metadata (rows before header)
        vts_metadata = pd.read_excel(
            input_file, 
            sheet_name=structure['vts_sheet'],
            header=None, 
            nrows=vts_header_row
        )
        
        # Load VTS data
        vts_data = pd.read_excel(
            input_file,
            sheet_name=structure['vts_sheet'],
            header=vts_header_row
        )
        
        # Load Tags data (keep original for second tab)
        tags_data_original = pd.read_excel(
            input_file,
            sheet_name=structure['tags_sheet'],
            header=None  # Keep all rows including instructions
        )
            
        # Load Tags data for merging
        tags_data = pd.read_excel(
            input_file,
            sheet_name=structure['tags_sheet'],
            header=tags_header_row
        )
        
        # Merge Click URL from tags sheet into VTS data
        vts_data = self._merge_click_urls_from_tags(vts_data, tags_data)
        
        # Standardize and reorder columns to match template
        vts_data = self._reorder_columns_to_template(vts_data)
        
        # Format dates
        vts_data = self._format_dates(vts_data)
        
        # Clean NaN values
        vts_data = vts_data.fillna("")
        vts_metadata = vts_metadata.fillna("")
        tags_data_original = tags_data_original.fillna("")
        
        # Save to Excel with formatting and second tab
        self._save_excel_formatted(
            vts_metadata, 
            vts_data, 
            tags_data_original,
            structure['tags_sheet'],
            output_file, 
            vts_header_row
        )
        
        logger.info(f"Trafficking sheet generated: {output_file}")
        return output_file
    
    def _merge_click_urls_from_tags(self, vts_data: pd.DataFrame, tags_data: pd.DataFrame) -> pd.DataFrame:
        """
        Merge Click URL (Update_Clicktag1) from tags sheet into VTS data.
        
        Matches on Placement ID columns:
        - VTS has 'Placement ID' (3rd Party) and 'Placement ID.1' (Tracking)
        - Tags has 'Placement ID' and 'Update_Clicktag1' (the click URL)
        
        Args:
            vts_data: Main trafficking sheet data
            tags_data: Tags sheet data with Placement ID and Update_Clicktag1
            
        Returns:
            Updated vts_data with Click URL populated
        """
        logger.info("Merging Click URLs from tags sheet...")
        
        # Build lookup dict from tags: Placement ID -> Update_Clicktag1
        click_url_lookup = {}
        
        # Find the Placement ID and Click URL columns in tags
        placement_id_col = None
        click_url_col = None
        
        for col in tags_data.columns:
            col_lower = str(col).lower().strip()
            if 'placement id' in col_lower and 'external' not in col_lower:
                placement_id_col = col
            elif 'clicktag' in col_lower or 'click' in col_lower:
                click_url_col = col
        
        if not placement_id_col or not click_url_col:
            logger.warning(f"Could not find Placement ID or Click URL columns in tags. Found: {list(tags_data.columns)}")
            return vts_data
        
        logger.info(f"Using tags columns: Placement ID='{placement_id_col}', Click URL='{click_url_col}'")
        
        # Build lookup
        for idx, row in tags_data.iterrows():
            raw_pid = row.get(placement_id_col, '')
            if pd.isna(raw_pid) or raw_pid == '':
                continue
            
            # Normalize placement ID (remove .0 from floats)
            pid = str(raw_pid).strip()
            if pid.endswith('.0'):
                pid = pid[:-2]
            
            click_url = row.get(click_url_col, '')
            if pd.notna(click_url) and click_url:
                click_url_lookup[pid] = str(click_url)
        
        logger.info(f"Built click URL lookup with {len(click_url_lookup)} entries")
        
        # Find Placement ID columns in VTS data
        vts_placement_cols = []
        for col in vts_data.columns:
            col_str = str(col).lower()
            if 'placement id' in col_str:
                vts_placement_cols.append(col)
        
        logger.info(f"VTS Placement ID columns: {vts_placement_cols}")
        
        # Ensure Click URL column exists and is string type
        if 'Click URL' not in vts_data.columns:
            vts_data['Click URL'] = ''
        else:
            # Convert existing column to string to avoid dtype issues
            vts_data['Click URL'] = vts_data['Click URL'].astype(str).replace('nan', '')
        
        # Merge: for each row, try to find matching Click URL
        merged_count = 0
        for idx, row in vts_data.iterrows():
            # Try each placement ID column
            for pid_col in vts_placement_cols:
                raw_pid = row.get(pid_col, '')
                if pd.isna(raw_pid) or raw_pid == '':
                    continue
                
                # Normalize
                pid = str(raw_pid).strip()
                if pid.endswith('.0'):
                    pid = pid[:-2]
                
                # Look up click URL
                if pid in click_url_lookup:
                    current_url = vts_data.at[idx, 'Click URL']
                    if pd.isna(current_url) or current_url == '':
                        vts_data.at[idx, 'Click URL'] = click_url_lookup[pid]
                        merged_count += 1
                        break  # Found a match, move to next row
        
        logger.info(f"Merged Click URLs for {merged_count}/{len(vts_data)} rows")
        return vts_data
    
    def _reorder_columns_to_template(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Reorder and rename columns to match template exactly.
        Template has 23 columns ending with '#'.
        """
        # Map input columns to template columns
        column_mapping = {
            'Start Date': 'Start Date',
            'End Date': 'End Date',
            'Operative ID#': 'Operative ID#',
            'Operative ID': 'Operative ID#',  # Rename to match template
            'Line Name': 'Line Name',
            'Product Name': 'Product Name',
            'Billable Third-Party Server': 'Billable Third-Party Server',
            'Creative Start': 'Creative Start',
            'Creative End': 'Creative End',
            'Platform': 'Platform',
            'Video Length': 'Video Length',
            'Creative Size (Display)': 'Creative Size (Display)',
            'Creative Size': 'Creative Size (Display)',
            'Creative Weighting': 'Creative Weighting',
            'Special Instructions for CM': 'Special Instructions for CM',
            'Special Instructions': 'Special Instructions for CM',
            'ISCI Codes': 'ISCI Codes',
            'Click URL': 'Click URL',
            'File Names (.MOV/MP4, Statics, Skybox)': 'File Names (.MOV/MP4, Statics, Skybox)',
            'File Names': 'File Names (.MOV/MP4, Statics, Skybox)',
            'Download Links': 'Download Links',
            'Operative Notes': 'Operative Notes',
            '#': '#',
        }
        
        # Rename columns
        df = df.rename(columns=column_mapping)
        
        # Handle duplicate Placement ID columns (positions 13-14 and 15-16)
        cols = df.columns.tolist()
        
        # Find Placement ID columns by position
        placement_id_positions = [i for i, c in enumerate(cols) if 'Placement ID' in str(c)]
        placement_name_positions = [i for i, c in enumerate(cols) if 'Placement Name' in str(c)]
        
        # Rename based on position (13-14 = 3rd Party, 15-16 = Tracking)
        new_cols = cols.copy()
        if len(placement_id_positions) >= 1 and placement_id_positions[0] == 13:
            new_cols[13] = 'Placement ID'
        if len(placement_name_positions) >= 1 and placement_name_positions[0] == 14:
            new_cols[14] = 'Placement Name'
        if len(placement_id_positions) >= 2:
            new_cols[placement_id_positions[1]] = 'Placement ID.1'
        if len(placement_name_positions) >= 2:
            new_cols[placement_name_positions[1]] = 'Placement Name.1'
        
        df.columns = new_cols
        
        # Create output dataframe with template column order
        output_df = pd.DataFrame()
        
        for template_col in self.TEMPLATE_COLUMNS:
            if template_col in df.columns:
                output_df[template_col] = df[template_col]
            else:
                # Add empty column if not in source
                output_df[template_col] = ""

        # Post-fix: some client files are shifting Creative Size into Platform (I) or Video Length (J).
        # If Creative Size (Display) is empty but Platform/Video Length contains a size pattern, move it into column K.
        output_df = self._fix_creative_size_column_shift(output_df)

        return output_df

    def _fix_creative_size_column_shift(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Fix known client issue where Creative Size values are mistakenly placed in:
          - Column I (Platform) OR
          - Column J (Video Length)
        while Column K (Creative Size (Display)) is empty.

        We only move values that look like sizes (e.g., '300x250', '728x90', '1x1')
        or strings that contain such a size (e.g., 'MPU 300x250').
        """
        if 'Creative Size (Display)' not in df.columns:
            return df

        size_re = re.compile(r'(\d{1,4}\s*x\s*\d{1,4})', re.IGNORECASE)

        def is_empty(v) -> bool:
            if v is None:
                return True
            s = str(v).strip()
            return s == "" or s.lower() == "nan"

        def extract_size(v: str) -> Optional[str]:
            if not v:
                return None
            s = str(v).strip()
            # Common special-case
            if s.lower() == "1x1":
                return "1x1"
            m = size_re.search(s)
            if not m:
                return None
            return m.group(1).replace(" ", "")

        src_cols = []
        if 'Video Length' in df.columns:
            src_cols.append('Video Length')
        if 'Platform' in df.columns:
            src_cols.append('Platform')

        if not src_cols:
            return df

        # Ensure destination is string-like to avoid dtype warnings
        try:
            df['Creative Size (Display)'] = df['Creative Size (Display)'].astype(str).replace('nan', '')
        except Exception:
            pass

        moved = 0
        for idx, row in df.iterrows():
            if not is_empty(row.get('Creative Size (Display)')):
                continue

            for src in src_cols:
                val = row.get(src)
                if is_empty(val):
                    continue

                size = extract_size(val)
                if size:
                    df.at[idx, 'Creative Size (Display)'] = size
                    # Clear the source cell only if it was purely a size value
                    # (If it contains other info like 'Banner 320x50', keep Platform intact.)
                    if str(val).strip().replace(" ", "").lower() in (size.lower(), "1x1"):
                        df.at[idx, src] = ""
                    moved += 1
                    break

        if moved:
            logger.info(f"Fixed creative size column shift for {moved} rows (moved into 'Creative Size (Display)')")
        return df
    
    def _format_dates(self, df: pd.DataFrame) -> pd.DataFrame:
        """Format date columns as M/D/YY (no leading zeros, 2-digit year)."""
        date_columns = ['Start Date', 'End Date', 'Creative Start', 'Creative End']
        
        for col in date_columns:
            if col in df.columns:
                df[col] = df[col].apply(self._convert_date)
        
        return df
    
    def _convert_date(self, value) -> str:
        """Convert various date formats to M/D/YY (no leading zeros, 2-digit year)."""
        if pd.isna(value) or value == '':
            return ''
        
        try:
            # Check if it's Excel serial number
            float_val = float(value)
            # Excel base date is Dec 30, 1899
            dt = datetime(1899, 12, 30) + timedelta(days=float_val)
            # Format as M/D/YY (no leading zeros, 2-digit year) like 5/9/25
            return f"{dt.month}/{dt.day}/{dt.strftime('%y')}"
        except (ValueError, TypeError):
            # Try parsing as date string
            try:
                dt = pd.to_datetime(value)
                # Format as M/D/YY (no leading zeros, 2-digit year) like 5/9/25
                return f"{dt.month}/{dt.day}/{dt.strftime('%y')}"
            except:
                return str(value)
    
    def _save_excel_formatted(self, metadata: pd.DataFrame, data: pd.DataFrame,
                              tags_data: pd.DataFrame, tags_sheet_name: str,
                              output_file: str, header_row: int):
        """
        Save to Excel with proper formatting matching template EXACTLY:
        - Trafficking Sheet - TS_0212_024304.xls style
        - Two tabs: Export Layout + Tags
        - M/D/YY date format
        - Column widths from template
        - Header colors by section (Yellow, Gold, Light Blue, Green)
        - Arial 10pt Bold headers
        """
        with pd.ExcelWriter(output_file, engine='xlsxwriter') as writer:
            workbook = writer.book
            
            # === TAB 1: Export Layout (main trafficking sheet) ===
            sheet_name = 'Export Layout'
            
            # Write metadata (no header)
            metadata.to_excel(
                writer, 
                sheet_name=sheet_name,
                startrow=0,
                header=False,
                index=False
            )
            
            # Write data with header
            data.to_excel(
                writer,
                sheet_name=sheet_name,
                startrow=header_row,
                index=False
            )
            
            # Get worksheet for formatting
            worksheet = writer.sheets[sheet_name]
            
            # Define column widths (EXACT from template analysis)
            column_widths = {
                'A': 20,   # Start Date
                'B': 22,   # End Date
                'C': 16,   # Operative ID#
                'D': 45,   # Line Name
                'E': 45,   # Product Name
                'F': 26,   # Billable Third-Party Server
                'G': 14,   # Creative Start
                'H': 21,   # Creative End
                'I': 21,   # Platform
                'J': 13,   # Video Length
                'K': 17,   # Creative Size (Display)
                'L': 14,   # Creative Weighting
                'M': 18,   # Special Instructions for CM
                'N': 18,   # Placement ID (3rd Party)
                'O': 47,   # Placement Name (3rd Party)
                'P': 19,   # Placement ID.1 (Tracking)
                'Q': 21,   # Placement Name.1 (Tracking)
                'R': 23,   # ISCI Codes
                'S': 20,   # Click URL
                'T': 36,   # File Names
                'U': 20,   # Download Links
                'V': 20,   # Operative Notes
                'W': 20,   # #
            }
            
            # Apply column widths
            for col, width in column_widths.items():
                worksheet.set_column(f'{col}:{col}', width)
            
            # Define header formats by section (EXACT colors from template)
            # Cols A-F: Yellow #FFFF99 (255, 255, 153)
            header_yellow = workbook.add_format({
                'bold': True,
                'bg_color': '#FFFF99',
                'font_color': 'black',
                'font_name': 'Arial',
                'font_size': 10,
                'border': 1,
                'text_wrap': True,
                'valign': 'vcenter'
            })
            
            # Cols G-M, R-W: Gold #FFCC00 (255, 204, 0)
            header_gold = workbook.add_format({
                'bold': True,
                'bg_color': '#FFCC00',
                'font_color': 'black',
                'font_name': 'Arial',
                'font_size': 10,
                'border': 1,
                'text_wrap': True,
                'valign': 'vcenter'
            })
            
            # Cols N-O: Light Blue #99CCFF (153, 204, 255)
            header_blue = workbook.add_format({
                'bold': True,
                'bg_color': '#99CCFF',
                'font_color': 'black',
                'font_name': 'Arial',
                'font_size': 10,
                'border': 1,
                'text_wrap': True,
                'valign': 'vcenter'
            })
            
            # Cols P-Q: Green #008000 (0, 128, 0)
            header_green = workbook.add_format({
                'bold': True,
                'bg_color': '#008000',
                'font_color': 'black',
                'font_name': 'Arial',
                'font_size': 10,
                'border': 1,
                'text_wrap': True,
                'valign': 'vcenter'
            })
            
            # Metadata label format (bold Arial 10pt)
            metadata_format = workbook.add_format({
                'bold': True,
                'font_name': 'Arial',
                'font_size': 10
            })
            
            # Apply header formats by column position
            header_formats = {
                0: header_yellow,   # A - Start Date
                1: header_yellow,   # B - End Date
                2: header_yellow,   # C - Operative ID#
                3: header_yellow,   # D - Line Name
                4: header_yellow,   # E - Product Name
                5: header_yellow,   # F - Billable Third-Party Server
                6: header_gold,     # G - Creative Start
                7: header_gold,     # H - Creative End
                8: header_gold,     # I - Platform
                9: header_gold,     # J - Video Length
                10: header_gold,    # K - Creative Size (Display)
                11: header_gold,    # L - Creative Weighting
                12: header_gold,    # M - Special Instructions for CM
                13: header_blue,    # N - Placement ID (3rd Party)
                14: header_blue,    # O - Placement Name (3rd Party)
                15: header_green,   # P - Placement ID.1 (Tracking)
                16: header_green,   # Q - Placement Name.1 (Tracking)
                17: header_gold,    # R - ISCI Codes
                18: header_gold,    # S - Click URL
                19: header_gold,    # T - File Names
                20: header_gold,    # U - Download Links
                21: header_gold,    # V - Operative Notes
                22: header_gold,    # W - #
            }
            
            # Apply header format to row 19 (header_row, 0-indexed 18)
            for col_num, col_name in enumerate(data.columns):
                fmt = header_formats.get(col_num, header_gold)
                worksheet.write(header_row, col_num, col_name, fmt)
            
            # Apply metadata format to labels (rows 11-17)
            for row_idx in range(10, min(header_row, 18)):
                cell_val = metadata.iloc[row_idx, 0] if row_idx < len(metadata) else None
                if cell_val and pd.notna(cell_val):
                    worksheet.write(row_idx, 0, cell_val, metadata_format)
            
            # Set row height for header (39pt from template)
            worksheet.set_row(header_row, 39)
            
            # Set row heights for metadata rows (15pt from template)
            for row_idx in range(10, header_row):
                worksheet.set_row(row_idx, 15)
            
            # Set row height for data rows (14.25pt from template)
            for row_idx in range(header_row + 1, header_row + 1 + len(data)):
                worksheet.set_row(row_idx, 14.25)
            
            # === TAB 2: Tags (NWSL tags) ===
            tags_data.to_excel(
                writer,
                sheet_name=tags_sheet_name,
                header=False,
                index=False
            )
            
            # Format tags sheet
            tags_worksheet = writer.sheets[tags_sheet_name]
            tags_widths = {
                'A': 12,   # SLI
                'B': 15,   # Placement ID
                'C': 60,   # Placement Name
                'D': 20,   # Site
                'E': 10,   # Size
                'F': 80,   # Placement Tag
                'G': 80,   # Update_Clicktag1
            }
            for col, width in tags_widths.items():
                tags_worksheet.set_column(f'{col}:{col}', width)
        
        logger.info(f"Saved formatted: {output_file}")
    
    def _generate_with_gemini(self, input_file: str, output_file: str,
                              structure: Dict) -> str:
        """
        Generate using Gemini AI for non-standard formats.
        Falls back to default structure if Gemini is unavailable.
        """
        self._init_gemini()
        
        if not self.gemini_model:
            logger.warning("Gemini not available, trying with default structure")
            # Try with reasonable defaults instead of failing
            structure['vts_sheet'] = structure['sheet_names'][0] if structure['sheet_names'] else 'Sheet1'
            structure['vts_header_row'] = 18  # Common header row
            structure['tags_sheet'] = structure['sheet_names'][1] if len(structure['sheet_names']) > 1 else None
            structure['tags_header_row'] = 4
            return self._generate_standard(input_file, output_file, structure)
        
        logger.info("Processing with Gemini AI...")
        
        # Read all sheets as text/JSON
        xl = pd.ExcelFile(input_file)
        sheets_data = {}
        
        for sheet_name in xl.sheet_names[:3]:  # Limit to first 3 sheets
            df = pd.read_excel(input_file, sheet_name=sheet_name, header=None)
            # Convert to simplified format for Gemini
            sheets_data[sheet_name] = df.head(50).to_dict()
        
        # Create prompt
        prompt = f"""
        I have an Excel file with ad trafficking data. Please analyze and create a trafficking sheet.
        
        File contains these sheets: {list(sheets_data.keys())}
        
        Sample data from first sheet:
        {str(sheets_data[xl.sheet_names[0]])[:2000]}
        
        Please identify:
        1. Which columns contain: Start Date, End Date, Operative ID, Line Name, Placement ID
        2. Which sheet contains the tags/pixels data
        3. How to merge them (usually on Placement ID)
        
        Rules for output:
        - Dates should be M/D/YY format (no leading zeros, 2-digit year)
        - No NaN values (use empty string)
        - No merged cells
        - No blank rows between data
        
        Return a JSON object with:
        {{
            "vts_sheet": "sheet name",
            "vts_header_row": number,
            "tags_sheet": "sheet name", 
            "tags_header_row": number,
            "column_mapping": {{
                "source_col": "standard_col"
            }}
        }}
        """
        
        try:
            response = self.gemini_model.generate_content(prompt)
            
            # Parse Gemini's response
            import json
            response_text = response.text
            
            # Extract JSON from response
            json_start = response_text.find('{')
            json_end = response_text.rfind('}') + 1
            if json_start >= 0 and json_end > json_start:
                mapping = json.loads(response_text[json_start:json_end])
                
                # Update structure with Gemini's analysis
                structure['vts_sheet'] = mapping.get('vts_sheet', structure['sheet_names'][0])
                structure['vts_header_row'] = mapping.get('vts_header_row', 18)
                structure['tags_sheet'] = mapping.get('tags_sheet', structure['sheet_names'][1] if len(structure['sheet_names']) > 1 else None)
                structure['tags_header_row'] = mapping.get('tags_header_row', 4)
                structure['is_standard'] = True
                
                # Now use standard processing with Gemini's detected structure
                return self._generate_standard(input_file, output_file, structure)
            else:
                raise ValueError("Could not parse Gemini response")
            
        except Exception as e:
            logger.error(f"Gemini processing failed: {e}")
            # Last resort: try with default structure
            structure['vts_sheet'] = structure['sheet_names'][0]
            structure['vts_header_row'] = 18
            structure['tags_sheet'] = structure['sheet_names'][1] if len(structure['sheet_names']) > 1 else None
            structure['tags_header_row'] = 4
            return self._generate_standard(input_file, output_file, structure)
    
    def extract_operative_id(self, input_file: str) -> Optional[str]:
        """
        Extract Operative ID from input file (from row 12 / line 13 metadata).
        
        Args:
            input_file: Path to input Excel file
            
        Returns:
            Operative ID string or None
        """
        try:
            # Read metadata section (first 20 rows)
            df = pd.read_excel(input_file, sheet_name=0, header=None, nrows=20)
            
            # Look for "Operative ID:" label in column A, value in column B
            for idx, row in df.iterrows():
                if pd.notna(row.iloc[0]):
                    label = str(row.iloc[0]).strip().lower()
                    if 'operative id' in label and ':' in str(row.iloc[0]):
                        # Value is in next column
                        if len(row) > 1 and pd.notna(row.iloc[1]):
                            value = str(row.iloc[1]).strip()
                            # Remove .0 if it's a float
                            if value.endswith('.0'):
                                value = value[:-2]
                            logger.info(f"Found Operative ID in row {idx}: {value}")
                            return value
            
            # Fallback: Try reading from data section
            structure = self._detect_file_structure(input_file)
            if structure['vts_header_row']:
                df = pd.read_excel(input_file, sheet_name=0, header=structure['vts_header_row'])
                for col_name in ['Operative ID#', 'Operative ID']:
                    if col_name in df.columns:
                        first_val = df[col_name].dropna().iloc[0] if len(df[col_name].dropna()) > 0 else None
                        if first_val:
                            return str(int(first_val))
            
            return None
            
        except Exception as e:
            logger.error(f"Error extracting Operative ID: {e}")
            return None

    def extract_campaign_name(self, input_file: str) -> Optional[str]:
        """
        Extract Campaign Name from input file (from row 11 metadata).
        
        Args:
            input_file: Path to input Excel file
            
        Returns:
            Campaign Name string or None
        """
        try:
            # Read metadata section (first 20 rows)
            df = pd.read_excel(input_file, sheet_name=0, header=None, nrows=20)
            
            # Look for "Campaign Name:" label in column A, value in column B
            for idx, row in df.iterrows():
                if pd.notna(row.iloc[0]):
                    label = str(row.iloc[0]).strip().lower()
                    if 'campaign name' in label and ':' in str(row.iloc[0]):
                        # Value is in next column
                        if len(row) > 1 and pd.notna(row.iloc[1]):
                            value = str(row.iloc[1]).strip()
                            logger.info(f"Found Campaign Name in row {idx}: {value}")
                            return value
            
            logger.warning(f"Campaign Name not found in file metadata")
            return None
            
        except Exception as e:
            logger.error(f"Error extracting Campaign Name: {e}")
            return None

    def extract_advertiser(self, input_file: str) -> Optional[str]:
        """
        Extract Advertiser from input file metadata.
        
        Args:
            input_file: Path to input Excel file
            
        Returns:
            Advertiser string or None (if not found, return None - don't use default!)
        """
        try:
            # Read metadata section (first 20 rows)
            df = pd.read_excel(input_file, sheet_name=0, header=None, nrows=20)
            
            # Look for "Advertiser:" label in column A, value in column B
            for idx, row in df.iterrows():
                if pd.notna(row.iloc[0]):
                    label = str(row.iloc[0]).strip().lower()
                    if 'advertiser' in label and ':' in str(row.iloc[0]):
                        # Value is in next column
                        if len(row) > 1 and pd.notna(row.iloc[1]):
                            value = str(row.iloc[1]).strip()
                            if value:  # Only return if non-empty
                                logger.info(f"Found Advertiser in row {idx}: {value}")
                                return value
            
            logger.info(f"Advertiser not found in file metadata - will be skipped in naming")
            return None
            
        except Exception as e:
            logger.error(f"Error extracting Advertiser: {e}")
            return None


# Backwards compatibility alias
SheetGenerator = TraffickingSheetGenerator
