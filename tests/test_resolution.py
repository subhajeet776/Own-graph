"""Unit tests for deterministic identity resolution baseline (Part B)."""

import unittest

import tests  # noqa: F401
from owngraph.resolution import (
    EntityCandidate,
    ResolutionQuery,
    ResolutionStatus,
    normalize_name_ampersand,
    normalize_name_unicode,
    resolve_entity,
)


class TestIdentityResolution(unittest.TestCase):
    def setUp(self) -> None:
        self.tcs_in = EntityCandidate(
            entity_id="ent_tcs_in",
            legal_name="TATA CONSULTANCY SERVICES LIMITED",
            lei="335800ZJKU9GPQRE2U66",
            registration_authority="RA000394",
            registration_id="L22210MH1995PLC084781",
            jurisdiction="IN",
            entity_category="GENERAL",
        )
        self.tcs_no = EntityCandidate(
            entity_id="ent_tcs_no",
            legal_name="Tata Consultancy Services Limited",
            lei="254900C9EP3HFDT6EN57",
            registration_authority="RA000467",
            registration_id="991243728",
            jurisdiction="NO",
            entity_category="BRANCH",
        )
        self.mahindra = EntityCandidate(
            entity_id="ent_mm",
            legal_name="MAHINDRA AND MAHINDRA LIMITED",
            lei="3358003B573EV4KB4Z02",
            registration_authority="RA000394",
            registration_id="L65990MH1945PLC004558",
            jurisdiction="IN",
            entity_category="GENERAL",
        )

    def test_unicode_and_ampersand_normalization(self) -> None:
        self.assertEqual(normalize_name_unicode("  Ｔａｔａ   Sons  "), "tata sons")
        self.assertEqual(
            normalize_name_ampersand("Mahindra & Mahindra Limited"),
            "mahindra and mahindra limited",
        )

    def test_mahindra_ampersand_matches_and_variant(self) -> None:
        res = resolve_entity(
            ResolutionQuery(legal_name="Mahindra & Mahindra Limited", jurisdiction="IN", entity_category="GENERAL"),
            [self.mahindra, self.tcs_in],
        )
        self.assertEqual(res.status, ResolutionStatus.MATCHED)
        self.assertEqual(res.selected.candidate.lei, "3358003B573EV4KB4Z02")
        self.assertEqual(res.selected.match_tier, "NORMALIZED_AMPERSAND_NAME")

    def test_tcs_india_vs_norway_branch_constraints_and_preservation(self) -> None:
        # Without constraints -> ambiguous, neither silently selected.
        res_unconstrained = resolve_entity(
            ResolutionQuery(legal_name="Tata Consultancy Services Limited"),
            [self.tcs_in, self.tcs_no],
        )
        self.assertEqual(res_unconstrained.status, ResolutionStatus.AMBIGUOUS)
        self.assertIsNone(res_unconstrained.selected)
        self.assertEqual(len(res_unconstrained.candidates), 2)

        # With IN + GENERAL constraints -> selects IN GENERAL while retaining NO branch in candidate list.
        res_constrained = resolve_entity(
            ResolutionQuery(
                legal_name="Tata Consultancy Services Limited",
                jurisdiction="IN",
                entity_category="GENERAL",
            ),
            [self.tcs_in, self.tcs_no],
        )
        self.assertEqual(res_constrained.status, ResolutionStatus.MATCHED)
        self.assertEqual(res_constrained.selected.candidate.lei, "335800ZJKU9GPQRE2U66")
        excluded_branch = [c for c in res_constrained.candidates if c.candidate.lei == "254900C9EP3HFDT6EN57"]
        self.assertEqual(len(excluded_branch), 1)
        self.assertTrue(excluded_branch[0].excluded_by_constraint)

    def test_unrelated_similar_names_remain_ambiguous(self) -> None:
        c1 = EntityCandidate("e1", "INFOSYS TECHNOLOGIES LIMITED", lei="335800WZC4XXSC969Y89", jurisdiction="IN", entity_category="GENERAL")
        c2 = EntityCandidate("e2", "INFOSYS TECHNO LIMITED", lei="984500DUMMY000000002", jurisdiction="IN", entity_category="GENERAL")
        res = resolve_entity(ResolutionQuery(legal_name="Infosys Tech Limited", min_similarity=0.65), [c1, c2])
        self.assertEqual(res.status, ResolutionStatus.AMBIGUOUS)
        self.assertIsNone(res.selected)
        self.assertEqual(len(res.candidates), 2)

    def test_missing_registration_identifiers(self) -> None:
        cand = EntityCandidate(
            entity_id="ent_trust",
            legal_name="TATA SONS & CONSULTANCY SERVICES EMPLOYEES WELFARE TRUST",
            lei="335800Z51O14ZLJFOC20",
            registration_authority="RA888888",
            registration_id=None,
            jurisdiction="IN",
            entity_category="GENERAL",
        )
        res = resolve_entity(
            ResolutionQuery(legal_name="TATA SONS & CONSULTANCY SERVICES EMPLOYEES WELFARE TRUST"),
            [cand],
        )
        self.assertEqual(res.status, ResolutionStatus.MATCHED)
        self.assertIn("Missing registration_id on candidate", res.selected.reasons)

    def test_exact_lei_and_identifier_conflicts(self) -> None:
        res_ok = resolve_entity(
            ResolutionQuery(legal_name="TCS", lei="335800ZJKU9GPQRE2U66"),
            [self.tcs_in, self.tcs_no],
        )
        self.assertEqual(res_ok.status, ResolutionStatus.MATCHED)
        self.assertEqual(res_ok.selected.match_tier, "EXACT_LEI")

        res_conflict = resolve_entity(
            ResolutionQuery(
                legal_name="TCS",
                lei="335800ZJKU9GPQRE2U66",
                registration_authority="RA000394",
                registration_id="CONFLICTING_CIN",
            ),
            [self.tcs_in],
        )
        self.assertEqual(res_conflict.status, ResolutionStatus.CONFLICT)
        self.assertIsNone(res_conflict.selected)
        self.assertTrue(any(c.conflicts for c in res_conflict.candidates))


if __name__ == "__main__":
    unittest.main()
