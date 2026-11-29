use ainpl::{model::Program, search::find};
use serde_json::{Value, json};

fn graph() -> Program {
    let mut p = json!({
        "modules": {"svc":{"id":"svc","name":"WebServices"}, "cli":{"id":"cli","name":"Client"}},
        "types":{"t":{"id":"t","name":"ServicePolicy","module":"svc",
                 "cases":[{"id":"c","name":"Available","payload":"int"}]}},
        "functions": {}
    });
    for (id, name, module) in [
        ("a", "get_HTTPStatusCodes", "svc"),
        ("b", "HTTPStatus", "cli"),
        ("zzz", "Status", "cli"),
        ("aa", "InvoiceBoxes", "cli"),
        ("zz", "ShipmentBoxes", "svc"),
    ] {
        p["functions"][id] = json!({"id":id, "name":name, "module":module, "params":[],
                                    "returns":"int", "body":"12345"});
    }
    serde_json::from_value(p).unwrap()
}

fn ids(hits: &[Value]) -> Vec<&str> {
    hits.iter().map(|s| s["id"].as_str().unwrap()).collect()
}

#[test]
fn phrases_match_identifier_boundaries_without_scoring_duplicate_terms() {
    let p = graph();
    let hits = find(&p, "codes for HTTP status", None, 20);
    assert_eq!(ids(&hits), ["a", "b", "zzz"]);
    assert_eq!(hits[0]["matched_terms"], json!(["code", "http", "status"]));
    assert_eq!(hits[0]["score"], 6);
    assert_eq!(hits, find(&p, "CODES codes for http STATUS", None, 20));
    assert_eq!(ids(&find(&p, "STATUS", None, 1)), ["zzz"]);
}

#[test]
fn exact_ids_plural_normalization_and_deterministic_ties() {
    let p = graph();
    assert_eq!(ids(&find(&p, "a", None, 1)), ["a"]);
    assert_eq!(ids(&find(&p, "boxes", None, 2)), ["aa", "zz"]);
    assert_eq!(ids(&find(&p, "box", None, 1)), ["aa"]);
    assert_eq!(ids(&find(&p, "service policies", None, 1)), ["t"]);
    assert_eq!(find(&p, "int", None, 1)[0]["kind"], "primitive_type");
}

#[test]
fn scoping_and_parent_terms_include_type_cases() {
    let p = graph();
    let hits = find(&p, "available web policies", Some("svc"), 12);
    assert_eq!(hits[0]["id"], "c");
    assert_eq!(hits[0]["kind"], "constructor");
    assert_eq!(hits[0]["type"], "t");
    assert_eq!(
        hits[0]["matched_terms"],
        json!(["available", "policy", "web"])
    );
    assert!(hits.iter().all(|s| s["module"] == "svc"));
    assert!(find(&p, "available", Some("cli"), 5).is_empty());
    assert!(find(&p, "int", Some("cli"), 5).is_empty());
    assert_eq!(find(&p, "WebServices", None, 1)[0]["kind"], "module");
    assert_eq!(find(&p, "ServicePolicy", None, 1)[0]["kind"], "sum_type");
}

#[test]
fn empty_nonoverlap_and_implementation_text_produce_no_hits() {
    let p = graph();
    for query in ["", "   ", "?! ;-", "ultraviolet", "12345"] {
        assert!(find(&p, query, None, 12).is_empty(), "{query}");
    }
    assert!(find(&p, "http", None, 0).is_empty());
}
