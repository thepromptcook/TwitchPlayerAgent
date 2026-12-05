r"""Fine-tune a small local model on recorded decisions, so it decides the way the teacher did.

    python tools/dataset.py                 # logs/decisions.jsonl -> logs/dataset.jsonl
    python tools/finetune.py                # -> models/pokemon/: the LoRA, then a GGUF to run

Then run it with llama.cpp's server (Unsloth installs it while exporting; it writes no Ollama
Modelfile for Qwen3.5) and point the bot at it with [ai] provider = "openai":
    & $HOME\.unsloth\llama.cpp\build\bin\Release\llama-server.exe -m models\pokemon_gguf\Qwen3.5-2B.Q4_K_M.gguf --jinja --port 8081

Needs Unsloth on the PC with the GPU, in its own Python environment (see
https://unsloth.ai/docs/get-started/install/windows-installation: PyTorch with CUDA first, then
`pip install unsloth`). Windows: turn on long paths once (an admin PowerShell:
`New-ItemProperty -Path HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem -Name LongPathsEnabled
-Value 1 -PropertyType DWORD -Force`), or the GGUF step can't unpack llama.cpp; `--export` redoes
only that step. Defaults to Qwen3.5-2B: a 16-bit LoRA of it fits an 8 GB GPU (the 4B needs
about 10 GB; Unsloth advises against 4-bit training for Qwen3.5). This round is text only: the
model learns from the status it reads, which already says everything; the recorded screens are
for a later round. Only the answers are learned (the prompt's tokens don't count), and the
answer is the teacher's step wherever one was recorded (tools/dataset.py).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def text_only(messages: list[dict]) -> list[dict]:
    """The chat without pictures: each message's text parts joined."""
    plain = []
    for m in messages:
        content = m["content"]
        if isinstance(content, list):
            content = "\n".join(part["text"] for part in content if part.get("type") == "text")
        plain.append({"role": m["role"], "content": content})
    return plain


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", type=Path, default=Path("logs/dataset.jsonl"))
    p.add_argument("--model", default="unsloth/Qwen3.5-2B", help="the base model (Hugging Face name)")
    p.add_argument("--out", type=Path, default=Path("models/pokemon"))
    p.add_argument("--epochs", type=float, default=1, help="passes over the data (more: closer to memorizing)")
    p.add_argument("--max-length", type=int, default=4096, help="tokens per example (lower it if memory runs out)")
    p.add_argument("--four-bit", action="store_true", help="4-bit (QLoRA): fits bigger models, worse for Qwen3.5")
    p.add_argument("--export", action="store_true", help="no training: make the GGUF from <out>/lora again")
    args = p.parse_args()
    if args.export:
        from unsloth import FastLanguageModel
        model, tokenizer = FastLanguageModel.from_pretrained(model_name=str(args.out / "lora"),
                                                             max_seq_length=args.max_length, load_in_4bit=False,
                                                             load_in_16bit=True)
        return export(model, getattr(tokenizer, "tokenizer", tokenizer), args.out)
    rows = [json.loads(line) for line in args.data.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise SystemExit(f"No examples in {args.data}: run tools/dataset.py after a recorded run")

    from unsloth import FastLanguageModel  # first: it patches transformers
    from unsloth.chat_templates import train_on_responses_only
    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.model, max_seq_length=args.max_length, load_in_4bit=args.four_bit,
        load_in_16bit=not args.four_bit, full_finetuning=False)
    model = FastLanguageModel.get_peft_model(
        model, r=16, lora_alpha=16, lora_dropout=0, bias="none", random_state=3407,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        use_gradient_checkpointing="unsloth", max_seq_length=args.max_length)
    template = getattr(tokenizer, "tokenizer", tokenizer)  # a vision model's processor holds the tokenizer
    texts = [template.apply_chat_template(text_only(r["messages"]), tokenize=False) for r in rows]
    print(f"{len(texts)} examples from {args.data}")
    trainer = SFTTrainer(
        model=model, tokenizer=template, train_dataset=Dataset.from_dict({"text": texts}),
        args=SFTConfig(dataset_text_field="text", per_device_train_batch_size=1, gradient_accumulation_steps=4,
                       warmup_steps=10, num_train_epochs=args.epochs, learning_rate=2e-4, logging_steps=5,
                       optim="adamw_8bit", seed=3407, output_dir=str(args.out / "checkpoints"),
                       dataset_num_proc=1, report_to="none"))  # dataset_num_proc=1: Windows crashes otherwise
    trainer = train_on_responses_only(trainer, instruction_part="<|im_start|>user\n",
                                      response_part="<|im_start|>assistant\n")  # Qwen's chat format
    trainer.train()
    model.save_pretrained(str(args.out / "lora"))  # saved first: an export problem loses no training
    template.save_pretrained(str(args.out / "lora"))
    export(model, template, args.out)


def export(model, tokenizer, out: Path) -> None:
    """The GGUF (q4_k_m) Ollama or llama.cpp runs. Unsloth fetches llama.cpp for it: on Windows
    that needs long paths turned on (its zip has deep folders), see the README."""
    model.save_pretrained_gguf(str(out), tokenizer, quantization_method="q4_k_m")
    print(f"Done: the GGUF is in {out}_gguf. Run it with llama.cpp's llama-server (-m <that .gguf> --jinja "
          f"--port 8081) and [ai] provider = \"openai\".")


if __name__ == "__main__":
    main()
