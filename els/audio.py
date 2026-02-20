"""
ELS Audio Module
Fine-tuning audio models: Whisper (ASR), TTS, and audio classification.
"""

import logging
import torch
from typing import Optional, List, Dict, Any, Tuple, Union
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("els.audio")


@dataclass
class AudioConfig:
    """Configuration for audio model training"""
    model_type: str = "whisper"  # whisper, tts, wav2vec2
    language: str = "pt"  # Target language
    task: str = "transcribe"  # transcribe, translate
    sample_rate: int = 16000
    max_duration: float = 30.0  # Max audio duration in seconds
    batch_size: int = 8
    learning_rate: float = 1e-5
    max_steps: int = 1000


def load_whisper(
    model_name: str = "openai/whisper-large-v3",
    language: str = "pt",
    task: str = "transcribe",
    device_map: str = "auto"
) -> Tuple[Any, Any, Any]:
    """
    Load Whisper model for ASR fine-tuning.
    
    Args:
        model_name: Whisper model variant
        language: Target language code
        task: 'transcribe' or 'translate'
        device_map: Device mapping
    
    Returns:
        Tuple of (model, processor, feature_extractor)
    
    Example:
        >>> model, processor, fe = els.audio.load_whisper("openai/whisper-small", language="pt")
    """
    from transformers import WhisperForConditionalGeneration, WhisperProcessor, WhisperFeatureExtractor
    
    model = WhisperForConditionalGeneration.from_pretrained(
        model_name,
        device_map=device_map,
        torch_dtype=torch.float16
    )
    
    processor = WhisperProcessor.from_pretrained(model_name)
    feature_extractor = WhisperFeatureExtractor.from_pretrained(model_name)
    
    # Set language and task
    model.config.forced_decoder_ids = processor.get_decoder_prompt_ids(
        language=language,
        task=task
    )
    
    logger.info(f"Whisper loaded: {model_name} (lang={language}, task={task})")
    return model, processor, feature_extractor


def load_tts_model(
    model_name: str = "microsoft/speecht5_tts",
    device_map: str = "auto"
) -> Tuple[Any, Any]:
    """
    Load TTS (Text-to-Speech) model.
    
    Args:
        model_name: TTS model name
        device_map: Device mapping
    
    Returns:
        Tuple of (model, processor)
    
    Example:
        >>> model, processor = els.audio.load_tts_model("microsoft/speecht5_tts")
    """
    from transformers import SpeechT5Processor, SpeechT5ForTextToSpeech
    
    processor = SpeechT5Processor.from_pretrained(model_name)
    model = SpeechT5ForTextToSpeech.from_pretrained(
        model_name,
        device_map=device_map
    )
    
    logger.info(f"TTS model loaded: {model_name}")
    return model, processor


def load_audio_classifier(
    model_name: str = "facebook/wav2vec2-base",
    num_labels: int = 2,
    device_map: str = "auto"
) -> Tuple[Any, Any]:
    """
    Load audio classification model (emotion, speaker, genre, etc.).
    
    Args:
        model_name: Base model name
        num_labels: Number of classification labels
        device_map: Device mapping
    
    Returns:
        Tuple of (model, feature_extractor)
    
    Example:
        >>> model, fe = els.audio.load_audio_classifier("facebook/wav2vec2-base", num_labels=4)
    """
    from transformers import Wav2Vec2ForSequenceClassification, Wav2Vec2FeatureExtractor
    
    model = Wav2Vec2ForSequenceClassification.from_pretrained(
        model_name,
        num_labels=num_labels,
        device_map=device_map
    )
    
    feature_extractor = Wav2Vec2FeatureExtractor.from_pretrained(model_name)
    
    logger.info(f"Audio classifier loaded: {model_name} ({num_labels} labels)")
    return model, feature_extractor


def prepare_asr_dataset(
    path: str,
    audio_column: str = "audio",
    text_column: str = "text",
    processor: Any = None,
    sample_rate: int = 16000
) -> Any:
    """
    Prepare dataset for ASR (Automatic Speech Recognition) training.
    
    Args:
        path: Dataset path (local or HuggingFace)
        audio_column: Column containing audio
        text_column: Column containing transcriptions
        processor: Whisper processor
        sample_rate: Target sample rate
    
    Returns:
        Processed dataset
    
    Example:
        >>> dataset = els.audio.prepare_asr_dataset(
        ...     "mozilla-foundation/common_voice_11_0",
        ...     audio_column="audio",
        ...     text_column="sentence"
        ... )
    """
    from datasets import load_dataset, Audio
    
    # Load dataset
    if Path(path).exists():
        dataset = load_dataset("audiofolder", data_dir=path)['train']
    else:
        dataset = load_dataset(path, split="train")
    
    # Resample audio
    dataset = dataset.cast_column(audio_column, Audio(sampling_rate=sample_rate))
    
    if processor:
        def prepare_example(batch):
            audio = batch[audio_column]
            batch["input_features"] = processor(
                audio["array"],
                sampling_rate=audio["sampling_rate"],
                return_tensors="pt"
            ).input_features[0]
            batch["labels"] = processor.tokenizer(batch[text_column]).input_ids
            return batch
        
        dataset = dataset.map(prepare_example)
    
    logger.info(f"ASR dataset prepared: {len(dataset)} examples")
    return dataset


def prepare_tts_dataset(
    path: str,
    text_column: str = "text",
    audio_column: str = "audio",
    speaker_column: Optional[str] = None
) -> Any:
    """
    Prepare dataset for TTS training.
    
    Args:
        path: Dataset path
        text_column: Column with text
        audio_column: Column with audio
        speaker_column: Column with speaker embeddings (optional)
    
    Returns:
        Processed dataset
    """
    from datasets import load_dataset, Audio
    
    dataset = load_dataset(path, split="train")
    dataset = dataset.cast_column(audio_column, Audio(sampling_rate=16000))
    
    logger.info(f"TTS dataset prepared: {len(dataset)} examples")
    return dataset


def setup_whisper_trainer(
    model: Any,
    processor: Any,
    dataset: Any,
    config: Optional[AudioConfig] = None,
    **kwargs
) -> Any:
    """
    Setup trainer for Whisper fine-tuning.
    
    Args:
        model: Whisper model
        processor: Whisper processor
        dataset: Prepared ASR dataset
        config: Audio configuration
    
    Returns:
        Configured Trainer
    
    Example:
        >>> trainer = els.audio.setup_whisper_trainer(model, processor, dataset)
        >>> trainer.train()
    """
    from transformers import Seq2SeqTrainer, Seq2SeqTrainingArguments
    
    if config is None:
        config = AudioConfig()
    
    from .utils import detect_training_dtype, setup_gpu_optimizations
    setup_gpu_optimizations()
    fp16, bf16 = detect_training_dtype()

    training_args = Seq2SeqTrainingArguments(
        output_dir="./whisper_output",
        per_device_train_batch_size=config.batch_size,
        learning_rate=config.learning_rate,
        max_steps=config.max_steps,
        gradient_accumulation_steps=2,
        fp16=fp16,
        bf16=bf16,
        predict_with_generate=True,
        generation_max_length=225,
        logging_steps=25,
        save_steps=500,
        eval_strategy="steps",
        eval_steps=500,
        report_to="none",
        dataloader_pin_memory=torch.cuda.is_available(),
        dataloader_num_workers=4 if torch.cuda.is_available() else 0,
        **kwargs
    )
    
    # Data collator for Whisper
    from dataclasses import dataclass
    
    @dataclass
    class DataCollatorSpeechSeq2Seq:
        processor: Any
        
        def __call__(self, features):
            input_features = [{"input_features": f["input_features"]} for f in features]
            batch = self.processor.feature_extractor.pad(input_features, return_tensors="pt")
            
            label_features = [{"input_ids": f["labels"]} for f in features]
            labels_batch = self.processor.tokenizer.pad(label_features, return_tensors="pt")
            
            labels = labels_batch["input_ids"].masked_fill(
                labels_batch.attention_mask.ne(1), -100
            )
            batch["labels"] = labels
            return batch
    
    trainer = Seq2SeqTrainer(
        model=model,
        args=training_args,
        train_dataset=dataset,
        data_collator=DataCollatorSpeechSeq2Seq(processor=processor),
        tokenizer=processor.feature_extractor
    )
    
    logger.info("Whisper trainer configured")
    return trainer


def setup_audio_classifier_trainer(
    model: Any,
    feature_extractor: Any,
    dataset: Any,
    config: Optional[AudioConfig] = None,
    **kwargs
) -> Any:
    """
    Setup trainer for audio classification.
    
    Args:
        model: Audio classification model
        feature_extractor: Feature extractor
        dataset: Classification dataset
        config: Audio configuration
    
    Returns:
        Configured Trainer
    """
    from transformers import Trainer, TrainingArguments
    
    if config is None:
        config = AudioConfig(model_type="wav2vec2")
    
    training_args = TrainingArguments(
        output_dir="./audio_classifier_output",
        per_device_train_batch_size=config.batch_size,
        learning_rate=config.learning_rate,
        max_steps=config.max_steps,
        fp16=torch.cuda.is_available(),
        logging_steps=10,
        save_steps=500,
        report_to="none",
        **kwargs
    )
    
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=dataset,
        tokenizer=feature_extractor
    )
    
    logger.info("Audio classifier trainer configured")
    return trainer


def run_audio_training(trainer: Any, resume_from_checkpoint: Optional[str] = None) -> Any:
    """Execute audio model training."""
    logger.info("Starting Audio Training...")
    result = trainer.train(resume_from_checkpoint=resume_from_checkpoint)
    logger.info("Audio Training Complete!")
    return result


def transcribe(
    model: Any,
    processor: Any,
    audio_path: str,
    language: str = "pt"
) -> str:
    """
    Transcribe audio file using fine-tuned Whisper.
    
    Args:
        model: Fine-tuned Whisper model
        processor: Whisper processor
        audio_path: Path to audio file
        language: Language code
    
    Returns:
        Transcribed text
    """
    import librosa
    
    audio, sr = librosa.load(audio_path, sr=16000)
    input_features = processor(audio, sampling_rate=16000, return_tensors="pt").input_features
    
    forced_decoder_ids = processor.get_decoder_prompt_ids(language=language, task="transcribe")
    
    with torch.no_grad():
        predicted_ids = model.generate(
            input_features.to(model.device),
            forced_decoder_ids=forced_decoder_ids
        )
    
    transcription = processor.batch_decode(predicted_ids, skip_special_tokens=True)[0]
    return transcription


def synthesize_speech(
    model: Any,
    processor: Any,
    text: str,
    speaker_embeddings: Optional[torch.Tensor] = None,
    output_path: Optional[str] = None
) -> torch.Tensor:
    """
    Synthesize speech from text using TTS model.
    
    Args:
        model: TTS model
        processor: TTS processor
        text: Text to synthesize
        speaker_embeddings: Speaker voice embeddings
        output_path: Optional path to save audio
    
    Returns:
        Audio waveform tensor
    """
    inputs = processor(text=text, return_tensors="pt")
    
    with torch.no_grad():
        if speaker_embeddings is not None:
            speech = model.generate_speech(
                inputs["input_ids"].to(model.device),
                speaker_embeddings.to(model.device)
            )
        else:
            speech = model.generate_speech(inputs["input_ids"].to(model.device))
    
    if output_path:
        import scipy.io.wavfile as wav
        wav.write(output_path, rate=16000, data=speech.cpu().numpy())
        logger.info(f"Audio saved to: {output_path}")
    
    return speech


# Export
__all__ = [
    'AudioConfig',
    'load_whisper',
    'load_tts_model',
    'load_audio_classifier',
    'prepare_asr_dataset',
    'prepare_tts_dataset',
    'setup_whisper_trainer',
    'setup_audio_classifier_trainer',
    'run_audio_training',
    'transcribe',
    'synthesize_speech'
]
