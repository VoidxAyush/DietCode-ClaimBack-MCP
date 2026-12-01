import json
import re
from pathlib import Path
from typing import Dict, Iterable, Mapping

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig


BASE_DIR = Path(__file__).resolve().parent
SAMPLE_CASE_PATH = BASE_DIR / "sample_data" / "case_cb_204.json"
SAMPLE_PHONE = "+91 9876543210"
REPLACEMENTS = {
    "PERSON": "[PATIENT_NAME_MASKED]",
    "PHONE_NUMBER": "[PHONE_NUMBER_MASKED]",
    "POLICY_ID": "[POLICY_ID_MASKED]",
}
PHONE_PATTERN = r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)"


def create_analyzer(sensitive_values: Mapping[str, Iterable[str]]) -> AnalyzerEngine:
    provider = NlpEngineProvider(
        nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}],
        }
    )
    analyzer = AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["en"])
    analyzer.registry.add_recognizer(
        PatternRecognizer(
            supported_entity="PHONE_NUMBER",
            supported_language="en",
            patterns=[Pattern(name="india_mobile", regex=PHONE_PATTERN, score=0.9)],
        )
    )

    for entity, values in sensitive_values.items():
        patterns = [
            Pattern(
                name=f"known_{entity.lower()}_{index}",
                regex=rf"(?<!\w){re.escape(value)}(?!\w)",
                score=1.0,
            )
            for index, value in enumerate(values)
            if value
        ]
        if patterns:
            analyzer.registry.add_recognizer(
                PatternRecognizer(
                    supported_entity=entity,
                    supported_language="en",
                    patterns=patterns,
                )
            )

    return analyzer


def mask_sensitive_text(text: str, analyzer: AnalyzerEngine) -> str:
    findings = analyzer.analyze(text=text, language="en")
    operators = {
        "DEFAULT": OperatorConfig("replace", {"new_value": "[SENSITIVE_DATA_MASKED]"}),
        **{
            entity: OperatorConfig("replace", {"new_value": replacement})
            for entity, replacement in REPLACEMENTS.items()
        },
    }
    return AnonymizerEngine().anonymize(
        text=text,
        analyzer_results=findings,
        operators=operators,
    ).text


def run_local_test() -> None:
    with SAMPLE_CASE_PATH.open(encoding="utf-8") as sample_file:
        policyholder = json.load(sample_file)["policyholder"]

    sensitive_values = {
        "PERSON": [policyholder["name"]],
        "PHONE_NUMBER": [SAMPLE_PHONE],
        "POLICY_ID": [policyholder["policy_number"]],
    }
    sample = (
        f"Patient {policyholder['name']} can be reached at {SAMPLE_PHONE} "
        f"under policy {policyholder['policy_number']}."
    )
    masked = mask_sensitive_text(sample, create_analyzer(sensitive_values))

    for entity, replacement in REPLACEMENTS.items():
        assert replacement in masked, f"{entity} was not masked."
    for value in (policyholder["name"], SAMPLE_PHONE, policyholder["policy_number"]):
        assert value not in masked, "A sensitive sample value remained unmasked."

    print("Local Presidio masking test passed:")
    print(masked)


if __name__ == "__main__":
    run_local_test()
