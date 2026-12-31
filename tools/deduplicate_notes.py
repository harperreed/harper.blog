#!/usr/bin/env python
# ABOUTME: Identify duplicate notes without conflating different sources or images.
# ABOUTME: Keep the newest copy and support a read-only dry run.
import hashlib
import json
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

import frontmatter

from note_utils import get_note_id_from_title, normalize_content, normalize_url

# Centralized logging configuration
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler()
    ]
)

def find_and_analyze_notes(notes_dir):
    """
    Find all notes and analyze for duplicates.
    
    Args:
        notes_dir (str): Directory containing notes
        
    Returns:
        tuple: (duplicate_sets, all_notes)
            - duplicate_sets is a dict mapping content hash to list of duplicate note paths
            - all_notes is a dict mapping file path to metadata
    """
    notes_path = Path(notes_dir)
    all_notes = {}
    content_hash_map = {}
    
    # Track by note ID to preserve IDs
    note_id_map = {}
    
    for post_dir in notes_path.glob("**/"):
        index_file = post_dir / "index.md"
        if not index_file.is_file():
            continue
            
        try:
            post = frontmatter.load(index_file)
            
            # Extract key information
            creation_date = None
            date_str = post.get('date')
            if date_str:
                try:
                    if isinstance(date_str, str):
                        creation_date = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
                    else:
                        creation_date = date_str
                except (ValueError, TypeError):
                    logging.warning(f"Could not parse date {date_str} in {index_file}")
            
            # Get file stats as fallback date
            if not creation_date:
                file_stat = index_file.stat()
                creation_date = datetime.fromtimestamp(file_stat.st_mtime)
            
            # Normalize and hash content for comparison
            clean_content = normalize_content(post.content)
            # The importer moves images out of the body. Compare the bundle too.
            source = normalize_url(post.get("original_url"))
            assets = []
            for file in sorted(post_dir.iterdir()):
                if file.is_file() and file != index_file:
                    with file.open("rb") as stream:
                        assets.append(hashlib.file_digest(stream, "sha256").hexdigest())
            identity = json.dumps([source, clean_content, assets])
            content_hash = hashlib.sha256(identity.encode()).hexdigest()
            
            # Extract note ID
            note_id = get_note_id_from_title(post.get('title'))
            
            # Store metadata
            metadata = {
                'path': str(index_file),
                'dir_path': str(post_dir),
                'content': post.content,
                'clean_content': clean_content,
                'content_hash': content_hash,
                'date': creation_date,
                'note_id': note_id,
                'frontmatter': dict(post.metadata)
            }
            
            all_notes[str(index_file)] = metadata
            
            # Map content hash to file paths
            if clean_content or assets:
                content_hash_map.setdefault(content_hash, []).append(str(index_file))
            
            # Map note ID to file paths if available
            if note_id:
                if note_id not in note_id_map:
                    note_id_map[note_id] = []
                note_id_map[note_id].append(str(index_file))
                
        except Exception as e:
            logging.error(f"Error processing {index_file}: {e}")
    
    # Find duplicates
    duplicate_sets = {h: paths for h, paths in content_hash_map.items() if len(paths) > 1}
    duplicate_ids = {id: paths for id, paths in note_id_map.items() if len(paths) > 1}
    
    logging.info(f"Found {len(all_notes)} total notes")
    logging.info(f"Found {len(duplicate_sets)} sets of content duplicates")
    logging.info(f"Found {len(duplicate_ids)} sets of note ID duplicates")
    
    return duplicate_sets, all_notes

def get_log_path(notes_dir):
    """Get path for the deduplication log file."""
    base_dir = os.path.dirname(notes_dir)
    data_dir = os.path.join(base_dir, 'data')
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, 'deduplication_log.json')

def delete_duplicates(duplicate_sets, all_notes, dry_run=True):
    """
    Delete duplicate notes, keeping the most recent version of each.
    
    Args:
        duplicate_sets (dict): Maps content hash to list of duplicate note paths
        all_notes (dict): Maps file path to metadata
        dry_run (bool): If True, only log actions without performing them
        
    Returns:
        list: Information about deleted duplicates
    """
    action_log = []
    
    for content_hash, duplicate_paths in duplicate_sets.items():
        if len(duplicate_paths) <= 1:
            continue
            
        # Sort duplicates by date, newest first
        sorted_duplicates = sorted(
            duplicate_paths,
            key=lambda path: all_notes[path]['date'],
            reverse=True
        )
        
        # Keep the newest one
        keeper = sorted_duplicates[0]
        keeper_metadata = all_notes[keeper]
        
        for duplicate in sorted_duplicates[1:]:
            duplicate_metadata = all_notes[duplicate]
            duplicate_dir = Path(duplicate_metadata['dir_path'])
            
            # Log the action
            action = {
                'action': 'delete',
                'content_hash': content_hash,
                'keeper': {
                    'path': keeper,
                    'date': keeper_metadata['date'].isoformat(),
                    'note_id': keeper_metadata['note_id']
                },
                'duplicate': {
                    'path': duplicate,
                    'date': duplicate_metadata['date'].isoformat(),
                    'note_id': duplicate_metadata['note_id']
                }
            }
            action_log.append(action)
            
            # Perform the deletion if not a dry run
            if not dry_run:
                try:
                    if duplicate_dir.exists():
                        shutil.rmtree(duplicate_dir)
                        logging.info(f"Deleted duplicate: {duplicate_dir}")
                except Exception as e:
                    logging.error(f"Failed to delete {duplicate_dir}: {e}")
            else:
                logging.info(f"[DRY RUN] Would delete: {duplicate_dir}")
    
    return action_log

def main():
    """Main function to find and remove duplicate notes."""
    import argparse
    
    parser = argparse.ArgumentParser(description='Find and remove duplicate notes')
    parser.add_argument('--notes-dir', '-d', type=str, required=True, help='Directory containing notes')
    parser.add_argument('--dry-run', '-n', action='store_true', help='Dry run (do not delete any files)')
    args = parser.parse_args()
    
    notes_dir = args.notes_dir
    dry_run = args.dry_run
    
    if dry_run:
        logging.info("Running in DRY RUN mode. No files will be modified.")
    
    # Find and analyze duplicates
    duplicate_sets, all_notes = find_and_analyze_notes(notes_dir)
    
    if not duplicate_sets:
        logging.info("No duplicates found!")
        return
    
    # Delete duplicates and log actions
    action_log = delete_duplicates(duplicate_sets, all_notes, dry_run)
    if dry_run:
        logging.info(f"Would have deleted {len(action_log)} duplicate notes.")
        return
    
    # Save log
    log_path = get_log_path(notes_dir)
    with open(log_path, 'w', encoding='utf-8') as f:
        json.dump({
            'timestamp': datetime.now().isoformat(),
            'dry_run': dry_run,
            'total_notes': len(all_notes),
            'duplicate_sets': len(duplicate_sets),
            'actions': action_log
        }, f, indent=2)
    
    logging.info(f"Deduplication complete. Log saved to {log_path}")
    logging.info(f"Deleted {len(action_log)} duplicate notes.")

if __name__ == "__main__":
    main()
