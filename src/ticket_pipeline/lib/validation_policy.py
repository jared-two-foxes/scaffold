"""Structural requirements pinned by the caller before validation starts."""

from ticket_pipeline.lib.refs import require


def validate(policy):
    require(
        isinstance(policy, dict)
        and set(policy) == {"issuer", "schema", "checks", "review"}
        and type(policy["review"]) is bool
        and isinstance(policy["checks"], list)
        and policy["checks"]
        and all(
            isinstance(x, str) and x.strip()
            for x in [policy["issuer"], policy["schema"], *policy["checks"]]
        )
        and len(set(policy["checks"])) == len(policy["checks"]),
        "Expected issuer, schema, distinct required checks and a review flag",
    )


def legacy(schema):
    """Schema 3 clients declared the validation kind only on completion."""
    require(
        isinstance(schema, str) and schema in ("pi.feature-validation/v1", "pi.feature-checks/v1"),
        "Unsupported feature result schema",
    )
    return {
        "schema": schema,
        "issuer": "validation-record",
        "checks": ["build", "test"],
        "review": schema == "pi.feature-validation/v1",
    }


def assess(started, result):
    policy = started.get("policy")
    if policy is None:
        policy = legacy(result["schema"])
    require(result["schema"] == policy["schema"], "Unexpected feature result schema")
    review = result["review"]
    if not policy["review"]:
        require(review is None, "A checks-only result carries no review")
    if result["status"] != "PASSED":
        return policy
    checks = result["checks"]
    require(
        isinstance(checks, list)
        and all(
            isinstance(c, dict)
            and isinstance(c.get("name"), str)
            and type(c.get("exit_code")) is int
            and c["exit_code"] == 0
            and c.get("meaningful") is True
            for c in checks
        ),
        "Successful meaningful full build/test results required",
    )
    names = [c["name"] for c in checks]
    if "policy" in started:
        require(names == policy["checks"], "Checks do not match the approved validation plan")
    else:
        require(
            set(policy["checks"]) <= set(names),
            "Successful meaningful full build/test results required",
        )
    if policy["review"]:
        require(
            isinstance(review, dict)
            and review.get("status") == "APPROVED"
            and review.get("baseRef") == result["binding"]["baseline"]
            and review.get("headRef") == result["binding"]["head"]
            and isinstance(review.get("review_id"), str)
            and review["review_id"].strip(),
            "Matching independent feature review required",
        )
        if "policy" not in started:
            require(
                review.get("schema") == "review.result/v1"
                and review.get("reason") == "REVIEW_COMPLETED",
                "Matching independent feature review required",
            )
    return policy
