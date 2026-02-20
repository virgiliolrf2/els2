import sys
import os
import json
import unittest
from unittest.mock import MagicMock, patch

# Add parent directory to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Mock dependencies that might be missing or heavy
sys.modules['hivemind'] = MagicMock()
sys.modules['hivemind.hivemind_cli'] = MagicMock()
sys.modules['transformers'] = MagicMock()
sys.modules['redis'] = MagicMock()
sys.modules['stripe'] = MagicMock()

import elysium_master

class TestMVPFixes(unittest.TestCase):
    
    def test_get_dataset_info_real(self):
        """Test that get_dataset_info actually calls datasets library."""
        # We mock datasets to avoid actual network call, but verify the import and logic
        with patch.dict('sys.modules', {'datasets': MagicMock()}):
            import datasets
            mock_builder = MagicMock()
            mock_builder.info.splits = {'train': MagicMock(num_examples=12345)}
            datasets.load_dataset_builder.return_value = mock_builder
            
            count = elysium_master.get_dataset_info("fake/dataset")
            
            datasets.load_dataset_builder.assert_called_with("fake/dataset")
            self.assertEqual(count, 12345)

    def test_get_dataset_info_fallback(self):
        """Test fallback to 10000 on error."""
        with patch.dict('sys.modules', {'datasets': MagicMock()}):
            import datasets
            datasets.load_dataset_builder.side_effect = Exception("Network Error")
            
            count = elysium_master.get_dataset_info("error/dataset")
            self.assertEqual(count, 10000)

    @patch('elysium_master.CURRENT_MISSION', {"job_id": "test_job_123", "status": "ACTIVE", "logs": []})
    @patch('elysium_master.DB')
    @patch('elysium_master.TaskQueue')
    def test_schedule_job_json_creation(self, mock_queue, mock_db):
        """Test that schedule_job creates a JSON file."""
        import pathlib
        
        # Use a real path for STORAGE_DIR so operator / works
        test_path = pathlib.Path("C:/tmp/elysium_test")
        
        with patch('elysium_master.STORAGE_DIR', test_path):
            with patch('pathlib.Path.mkdir') as mock_mkdir:
                 # Mock file opening
                m = unittest.mock.mock_open()
                
                # Job Spec
                job_spec = {
                    "model": "gpt2",
                    "HyperParameters": {
                        "dataset": "imdb",
                        "epochs": 1
                    }
                }
                
                # Patch open to verify write
                with patch('builtins.open', m):
                    elysium_master.SCHEDULER.schedule_job(job_spec)
                    
                # Verify JSON write
                found_config_open = False
                for call in m.call_args_list:
                    args, _ = call
                    # args[0] will be a Path object, str() converts it
                    if str(args[0]).endswith('job_config.json') and args[1] == 'w':
                        found_config_open = True
                        break
                
                self.assertTrue(found_config_open, "Did not find open call for job_config.json with 'w' mode")
                
                # Verify Orchestrator map updated with ConfigUrl
                for worker_id, spec in elysium_master.SCHEDULER.topology_map.items():
                    self.assertIn('ConfigUrl', spec)
                    self.assertTrue(spec['ConfigUrl'].endswith('job_config.json'))

if __name__ == '__main__':
    unittest.main()
