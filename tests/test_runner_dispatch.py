import sys
import os
import unittest
from unittest.mock import MagicMock, patch

# Add parent directory to path to import elysium_runner
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Mock ELS library BEFORE importing elysium_runner
mock_els = MagicMock()
mock_llm = MagicMock()
mock_vision = MagicMock()
mock_audio = MagicMock()

sys.modules['els'] = mock_els
sys.modules['els.llm'] = mock_llm
sys.modules['els.vision'] = mock_vision
sys.modules['els.audio'] = mock_audio
sys.modules['els.data'] = MagicMock()

# Link attributes so imports work
mock_els.llm = mock_llm
mock_els.vision = mock_vision
mock_els.audio = mock_audio

import elysium_runner

class TestRunnerDispatch(unittest.TestCase):
    
    def setUp(self):
        # Patch Torch and OS in elysium_runner to avoid file writes
        self.patcher1 = patch('elysium_runner.torch')
        self.patcher2 = patch('elysium_runner.os')
        self.mock_torch = self.patcher1.start()
        self.mock_os = self.patcher2.start()
        
        # Ensure os.environ is a dict
        self.mock_os.environ = {}
        self.mock_os.path.exists.return_value = False
        
        # Reset Global Mocks
        mock_els.reset_mock()
        mock_llm.reset_mock()
        mock_vision.reset_mock()
        mock_audio.reset_mock()
    
    def tearDown(self):
        self.patcher1.stop()
        self.patcher2.stop()
        
    @patch('elysium_runner.discover_coordinator')
    @patch('elysium_runner.requests')
    def test_vision_dispatch(self, mock_requests, mock_discover):
        """Test if Vision model type routes to els.vision"""
        
        # Mock Config
        config = {
            'model_id': 'llava-hf/llava-1.5-7b-hf',
            'dataset': 'coco',
            'hyperparameters': {
                'model_type': 'vision',
                'lora_r': 32
            }
        }
        
        # Mock requests.get for get_task to return EMPTY so we break loop immediately
        mock_requests.get.return_value.json.return_value = {'task': 'EMPTY', 'reason': 'Finished'}
        
        # Mock Loading Functions
        mock_model = MagicMock()
        mock_model.state_dict.return_value = {} # Make it picklable
        elysium_runner.els.vision.load_model.return_value = (mock_model, MagicMock())
        
        # Run
        try:
            elysium_runner.run_work_stealing(config)
        except SystemExit:
            pass
            
        # Assertions
        elysium_runner.els.vision.load_model.assert_called()
        elysium_runner.els.llm.load_model.assert_not_called()
        print("✅ Vision Dispatch Verified")

    @patch('elysium_runner.discover_coordinator')
    @patch('elysium_runner.requests')
    def test_audio_dispatch(self, mock_requests, mock_discover):
        """Test if Audio model type routes to els.audio"""
        
        config = {
            'model_id': 'openai/whisper-large-v3',
            'dataset': 'common_voice',
            'hyperparameters': {
                'model_type': 'audio',
                'language': 'pt'
            }
        }
        
        mock_requests.get.return_value.json.return_value = {'task': 'EMPTY', 'reason': 'Finished'}
        mock_model = MagicMock()
        mock_model.state_dict.return_value = {}
        elysium_runner.els.audio.load_whisper.return_value = (mock_model, MagicMock(), MagicMock())
        
        try:
            elysium_runner.run_work_stealing(config)
        except SystemExit:
            pass
            
        elysium_runner.els.audio.load_whisper.assert_called()
        elysium_runner.els.vision.load_model.assert_not_called()
        print("✅ Audio Dispatch Verified")

    @patch('elysium_runner.discover_coordinator')
    @patch('elysium_runner.requests')
    def test_llm_dispatch(self, mock_requests, mock_discover):
        """Test if Default/LLM routes to els.llm"""
        
        config = {
            'model_id': 'meta-llama/Llama-2-7b',
            'dataset': 'wikitext',
            'hyperparameters': {
                'model_type': 'llm'
            }
        }
        
        mock_requests.get.return_value.json.return_value = {'task': 'EMPTY', 'reason': 'Finished'}
        mock_model = MagicMock()
        mock_model.state_dict.return_value = {}
        elysium_runner.els.llm.load_model.return_value = (mock_model, MagicMock())
        
        try:
            elysium_runner.run_work_stealing(config)
        except SystemExit:
            pass
            
        elysium_runner.els.llm.load_model.assert_called()
        elysium_runner.els.vision.load_model.assert_not_called()
        print("✅ LLM Dispatch Verified")

if __name__ == '__main__':
    unittest.main()
