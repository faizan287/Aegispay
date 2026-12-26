"""Train the final model on everything before the test period and save it. Usage: python -m aegispay.train"""
from pathlib import Path

from .models import MODEL_DIR, FraudModel, load_training_data, split_by_time

if __name__ == "__main__":
    x, when, truth = load_training_data(Path(__file__).parents[1] / "data/generated")
    s = split_by_time(x, when, truth)
    learn = s["train"].union(s["validate"])
    FraudModel().fit(x.loc[learn], truth.is_fraud[learn]).save(
        version="1", data="synthetic", payments=len(learn), fraud=int(truth.is_fraud[learn].sum()), trained_until="2025-08-31")
    print(f"Saved to {MODEL_DIR}: learned from {len(learn)} payments")
