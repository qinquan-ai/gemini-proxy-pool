import json
import unittest

from app.gateway.capability.protocol.embedding_adapter import (
    EmbeddingInputError,
    build_batch_payload,
    embedding_response_to_openai,
    normalize_embedding_model,
    normalize_inputs,
)


class EmbeddingAdapterTests(unittest.TestCase):
    def test_model_default_and_whitelist(self):
        self.assertEqual(normalize_embedding_model(None), "gemini-embedding-001")
        self.assertEqual(
            normalize_embedding_model(" gemini-embedding-001 "), "gemini-embedding-001"
        )
        self.assertEqual(
            normalize_embedding_model("gemini-embedding-2"), "gemini-embedding-2"
        )
        for rejected in (
            "text-embedding-004",
            "text-embedding-005",
            "gemini-embedding-1.0",
            "gemini-3.8-flash",
        ):
            with self.subTest(rejected=rejected):
                with self.assertRaises(EmbeddingInputError):
                    normalize_embedding_model(rejected)

    def test_inputs_str_and_list(self):
        self.assertEqual(normalize_inputs("hi"), ["hi"])
        self.assertEqual(normalize_inputs(["a", "b"]), ["a", "b"])
        with self.assertRaises(EmbeddingInputError):
            normalize_inputs([])
        with self.assertRaises(EmbeddingInputError):
            normalize_inputs([1, 2])

    def test_batch_payload_shape(self):
        payload = build_batch_payload(
            {
                "input": ["hello", "world"],
                "dimensions": 768,
                "encoding_format": "float",
            },
            model="gemini-embedding-001",
            task_type="RETRIEVAL_DOCUMENT",
        )
        self.assertEqual(len(payload["requests"]), 2)
        first = payload["requests"][0]
        self.assertEqual(first["model"], "models/gemini-embedding-001")
        self.assertEqual(first["content"]["parts"][0]["text"], "hello")
        self.assertEqual(first["taskType"], "RETRIEVAL_DOCUMENT")
        self.assertEqual(first["outputDimensionality"], 768)
        self.assertNotIn("embedContentConfig", first)

    def test_unsupported_encoding_format(self):
        with self.assertRaises(EmbeddingInputError):
            build_batch_payload(
                {"input": "hi", "encoding_format": "bytes"},
                model="gemini-embedding-001",
            )

    def test_response_to_openai_float(self):
        result = embedding_response_to_openai(
            {
                "embeddings": [{"values": [0.1, 0.2]}, {"values": [0.3, 0.4]}],
                "usageMetadata": {"promptTokenCount": 5},
            },
            model="gemini-embedding-001",
        )
        self.assertEqual(result["object"], "list")
        self.assertEqual([row["index"] for row in result["data"]], [0, 1])
        self.assertEqual(result["data"][0]["embedding"], [0.1, 0.2])
        self.assertEqual(result["usage"]["total_tokens"], 5)

    def test_response_to_openai_base64(self):
        result = embedding_response_to_openai(
            {"embeddings": [{"values": [1.0]}]},
            model="gemini-embedding-001",
            encoding_format="base64",
        )
        # float32 little-endian 1.0 = 00 00 80 3f -> AACAPw==
        self.assertEqual(result["data"][0]["embedding"], "AACAPw==")

    def test_response_no_embeddings(self):
        with self.assertRaises(ValueError):
            embedding_response_to_openai({}, model="gemini-embedding-001")

    def test_response_count_mismatch(self):
        with self.assertRaises(ValueError):
            embedding_response_to_openai(
                {"embeddings": [{"values": [0.1]}]},
                model="gemini-embedding-001",
                expected_count=2,
            )

    def test_response_dimension_mismatch(self):
        with self.assertRaises(ValueError):
            embedding_response_to_openai(
                {"embeddings": [{"values": [0.1]}]},
                model="gemini-embedding-001",
                expected_dimensions=768,
            )

    def test_response_empty_values(self):
        with self.assertRaises(ValueError):
            embedding_response_to_openai(
                {"embeddings": [{"values": []}]},
                model="gemini-embedding-001",
            )

    def test_response_uneven_dimensions(self):
        with self.assertRaises(ValueError):
            embedding_response_to_openai(
                {"embeddings": [{"values": [0.1]}, {"values": [0.1, 0.2]}]},
                model="gemini-embedding-001",
            )


if __name__ == "__main__":
    unittest.main()
