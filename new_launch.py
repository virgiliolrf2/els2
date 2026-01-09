from elysium_sdk import launch

# New "Code-as-Configuration" API
# No more "Estimator(entry_point='train.py')"
# No more ZIP files.

print("🚀 Launching Next-Gen Elysium Job...")

launch(
    model_id="distilbert-base-uncased-finetuned-sst-2-english", # S.O.T.A pre-built
    dataset="imdb", 
    hyperparameters={
        "epochs": 1, 
        "batch_size": 16,
        "max_steps": 20 # Short run for verification
    },
    compute="cpu",
    wait=True
)
