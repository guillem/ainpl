//! Editable, lossless projection of one function record.
use crate::{
    model::{Case, Contract, Function, Param, Ty, identifier},
    store::{Error, Result},
};
use serde::de::DeserializeOwned;
use serde_json::json;
use std::fmt::Write;

fn name(s: &str) -> String {
    if identifier(s) {
        s.to_string()
    } else {
        json!(s).to_string()
    }
}

fn expression(s: &str) -> String {
    // A quoted field is the lossless spelling for incomplete multi-line draft source.
    if s.starts_with('"') || s.chars().any(char::is_control) {
        json!(s).to_string()
    } else {
        s.to_string()
    }
}

pub fn render(f: &Function) -> String {
    let params = f
        .params
        .iter()
        .map(|p| format!("{}: {}", name(&p.name), p.ty))
        .collect::<Vec<_>>()
        .join(", ");
    let mut text = format!(
        "{}::{} @{}({params}) -> {}\n",
        name(&f.module),
        name(&f.name),
        name(&f.id),
        f.returns
    );
    for clause in &f.contract.requires {
        writeln!(text, "  requires {}", expression(clause)).unwrap();
    }
    for clause in &f.contract.ensures {
        writeln!(text, "  ensures {}", expression(clause)).unwrap();
    }
    write!(text, "  = {}", expression(&f.body)).unwrap();
    for case in &f.tests {
        write!(
            text,
            "\n  test {} {} => {}",
            json!(case.name),
            json!(case.args),
            json!(case.expected)
        )
        .unwrap();
    }
    text
}

struct Line<'a> {
    number: usize,
    text: &'a str,
    rest: &'a str,
}

impl<'a> Line<'a> {
    fn new(number: usize, text: &'a str) -> Self {
        Self {
            number,
            text,
            rest: text,
        }
    }

    fn whitespace(&mut self) {
        self.rest = self.rest.trim_start_matches([' ', '\t']);
    }

    fn error_at(&self, field: &str, extra: usize, message: impl Into<String>) -> Error {
        let column = self.text.len() - self.rest.len() + extra + 1;
        Error::new(
            "INVALID_PROJECTION",
            format!("Line {}, column {column}: {}", self.number, message.into()),
        )
        .details(json!({"line":self.number,"column":column,"field":field}))
    }

    fn error(&self, field: &str, message: impl Into<String>) -> Error {
        self.error_at(field, 0, message)
    }

    fn consume(&mut self, literal: &str) -> bool {
        self.whitespace();
        if let Some(rest) = self.rest.strip_prefix(literal) {
            self.rest = rest;
            true
        } else {
            false
        }
    }

    fn expect(&mut self, field: &str, literal: &str) -> Result<()> {
        if self.consume(literal) {
            Ok(())
        } else {
            Err(self.error(field, format!("expected '{literal}'")))
        }
    }

    fn end(&mut self, field: &str) -> Result<()> {
        self.whitespace();
        if self.rest.is_empty() {
            Ok(())
        } else {
            Err(self.error(field, "unexpected trailing text"))
        }
    }

    fn json<T: DeserializeOwned>(&mut self, field: &str, expected: &str) -> Result<T> {
        let mut stream = serde_json::Deserializer::from_str(self.rest).into_iter::<T>();
        let value = stream
            .next()
            .ok_or_else(|| self.error(field, format!("expected {expected}")))?
            .map_err(|e| {
                self.error_at(
                    field,
                    e.column().saturating_sub(1),
                    format!("expected {expected} ({e})"),
                )
            })?;
        self.rest = &self.rest[stream.byte_offset()..];
        Ok(value)
    }

    fn identifier(&mut self, field: &str) -> Result<String> {
        self.whitespace();
        if self.rest.starts_with('"') {
            return self.json(field, "a JSON string");
        }
        let end = self
            .rest
            .bytes()
            .take_while(|c| c.is_ascii_alphanumeric() || *c == b'_')
            .count();
        let word = &self.rest[..end];
        if !identifier(word) {
            return Err(self.error(field, "expected an identifier or a JSON-quoted draft name"));
        }
        self.rest = &self.rest[end..];
        Ok(word.to_string())
    }

    fn ty(&mut self, field: &str) -> Result<Ty> {
        self.whitespace();
        let end = self
            .rest
            .bytes()
            .take_while(|c| c.is_ascii_alphanumeric() || *c == b'_')
            .count();
        let ty = match &self.rest[..end] {
            "int" => Ty::Int,
            "bool" => Ty::Bool,
            _ => return Err(self.error(field, "expected type 'int' or 'bool'")),
        };
        self.rest = &self.rest[end..];
        Ok(ty)
    }

    fn header(mut self) -> Result<Function> {
        let module = self.identifier("module")?;
        self.expect("name", "::")?;
        let name = self.identifier("name")?;
        self.expect("id", "@")?;
        let id = self.identifier("id")?;
        self.expect("params", "(")?;
        let mut params = vec![];
        if !self.consume(")") {
            loop {
                let name = self.identifier("params")?;
                self.expect("params", ":")?;
                params.push(Param {
                    name,
                    ty: self.ty("params")?,
                });
                if self.consume(")") {
                    break;
                }
                self.expect("params", ",")?;
            }
        }
        self.expect("returns", "->")?;
        let returns = self.ty("returns")?;
        self.end("header")?;
        Ok(Function {
            id,
            name,
            module,
            params,
            returns,
            contract: Contract::default(),
            body: String::new(),
            tests: vec![],
        })
    }

    fn field(&mut self) -> &'a str {
        self.whitespace();
        let end = self.rest.find([' ', '\t']).unwrap_or(self.rest.len());
        let field = &self.rest[..end];
        self.rest = &self.rest[end..];
        // Exactly the first separator belongs to the projection. Any more spaces
        // in a raw expression belong to that expression, even in a broken draft.
        if !self.rest.is_empty() {
            self.rest = &self.rest[1..];
        }
        field
    }

    fn expr(&mut self, field: &str) -> Result<String> {
        if self.rest.starts_with('"') {
            let value = self.json(field, "a JSON-quoted expression")?;
            self.end(field)?;
            Ok(value)
        } else {
            Ok(self.rest.to_string())
        }
    }

    fn case(&mut self) -> Result<Case> {
        self.whitespace();
        let name = self.json("tests.name", "a JSON-quoted test name")?;
        self.whitespace();
        let args = self.json("tests.args", "a JSON array of int or bool arguments")?;
        self.expect("tests.expected", "=>")?;
        self.whitespace();
        let expected = self.json("tests.expected", "a JSON int or bool result")?;
        self.end("tests.expected")?;
        Ok(Case {
            name,
            args,
            expected,
        })
    }
}

pub fn parse(source: &str) -> Result<Function> {
    let mut rows = source
        .lines()
        .enumerate()
        .filter(|(_, s)| !s.trim_matches([' ', '\t']).is_empty())
        .map(|(i, s)| Line::new(i + 1, s));
    let first = rows
        .next()
        .ok_or_else(|| Line::new(1, "").error("header", "expected a function header"))?;
    let mut f = first.header()?;
    let mut body = false;
    for mut row in rows {
        row.whitespace();
        let start = row.rest;
        let field = row.field();
        match field {
            "requires" if !body && f.contract.ensures.is_empty() => {
                f.contract.requires.push(row.expr("contract.requires")?)
            }
            "ensures" if !body => f.contract.ensures.push(row.expr("contract.ensures")?),
            "=" if !body => {
                f.body = row.expr("body")?;
                body = true;
            }
            "test" if body => f.tests.push(row.case()?),
            _ => {
                row.rest = start;
                let message = match field {
                    "requires" => "put preconditions before postconditions and the body",
                    "ensures" => "put postconditions before the body",
                    "=" => "a function has exactly one body line",
                    "test" => "put tests after the body",
                    _ => "expected 'requires', 'ensures', '=', or 'test' at the start of the line",
                };
                return Err(row.error("field", message));
            }
        }
    }
    if !body {
        return Err(Line::new(source.lines().count() + 1, "")
            .error("body", "expected '= EXPRESSION' for the function body"));
    }
    Ok(f)
}
