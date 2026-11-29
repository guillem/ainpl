use crate::model::identifier;

const MAX_DEPTH: usize = 48;

#[derive(Debug)]
pub(super) struct Expr {
    pub offset: usize,
    height: usize,
    pub kind: Kind,
}

#[derive(Debug)]
pub(super) enum Kind {
    Int(i32),
    Bool(bool),
    Var(String),
    Unary(Unary, Box<Expr>),
    Binary(Op, Box<Expr>, Box<Expr>),
    If(Box<Expr>, Box<Expr>, Box<Expr>),
    Let(String, Box<Expr>, Box<Expr>),
    Call(String, Vec<Expr>),
    Construct(String, Vec<Expr>),
    Match(Box<Expr>, Vec<Arm>),
}

#[derive(Debug)]
pub(super) struct Arm {
    pub offset: usize,
    pub case: String,
    pub binding: Option<String>,
    pub body: Expr,
}

#[derive(Debug, Clone, Copy)]
pub(super) enum Unary {
    Not,
    Neg,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum Op {
    Or,
    And,
    Eq,
    Ne,
    Lt,
    Le,
    Gt,
    Ge,
    Add,
    Sub,
    Mul,
}

impl Op {
    fn token(self) -> &'static str {
        match self {
            Self::Or => "||",
            Self::And => "&&",
            Self::Eq => "==",
            Self::Ne => "!=",
            Self::Lt => "<",
            Self::Le => "<=",
            Self::Gt => ">",
            Self::Ge => ">=",
            Self::Add => "+",
            Self::Sub => "-",
            Self::Mul => "*",
        }
    }

    fn from_token(s: &str) -> Option<Self> {
        Some(match s {
            "||" => Self::Or,
            "&&" => Self::And,
            "==" => Self::Eq,
            "!=" => Self::Ne,
            "<" => Self::Lt,
            "<=" => Self::Le,
            ">" => Self::Gt,
            ">=" => Self::Ge,
            "+" => Self::Add,
            "-" => Self::Sub,
            "*" => Self::Mul,
            _ => return None,
        })
    }

    fn precedence(self) -> u8 {
        match self {
            Self::Or => 1,
            Self::And => 2,
            Self::Eq | Self::Ne => 3,
            Self::Lt | Self::Le | Self::Gt | Self::Ge => 4,
            Self::Add | Self::Sub => 5,
            Self::Mul => 6,
        }
    }
}

pub(super) struct ParseError {
    pub offset: usize,
    pub message: String,
}

impl ParseError {
    fn new(offset: usize, message: impl Into<String>) -> Self {
        Self {
            offset,
            message: message.into(),
        }
    }
}

pub(super) fn binding(s: &str) -> bool {
    identifier(s)
        && !matches!(
            s,
            "let" | "in" | "if" | "then" | "else" | "true" | "false" | "result"
        )
}

struct Parser<'a> {
    tokens: Vec<(usize, &'a str)>,
    index: usize,
}

pub(super) fn parse(input: &str) -> Result<Expr, ParseError> {
    if input.len() > 65_536 {
        return Err(ParseError::new(0, "expression exceeds 65536 bytes"));
    }
    let bytes = input.as_bytes();
    let mut tokens = Vec::new();
    let mut i = 0;
    while i < bytes.len() {
        let start = i;
        let c = bytes[i];
        i += 1;
        if c.is_ascii_whitespace() {
            continue;
        }
        if c.is_ascii_alphabetic() || c == b'_' {
            while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_') {
                i += 1;
            }
        } else if c.is_ascii_digit() {
            while i < bytes.len() && bytes[i].is_ascii_digit() {
                i += 1;
            }
        } else if matches!(
            (c, bytes.get(i)),
            (b'=' | b'!' | b'<' | b'>', Some(b'='))
                | (b'=', Some(b'>'))
                | (b'&', Some(b'&'))
                | (b'|', Some(b'|'))
        ) {
            i += 1;
        } else if !b"!=<>+-*@#(),{}".contains(&c) {
            return Err(ParseError::new(start, "unexpected character in expression"));
        }
        tokens.push((start, &input[start..i]));
        if tokens.len() > 4096 {
            return Err(ParseError::new(start, "expression exceeds 4096 tokens"));
        }
    }
    tokens.push((input.len(), ""));
    let mut parser = Parser { tokens, index: 0 };
    let result = parser.expr(0, 0)?;
    if !parser.peek().is_empty() {
        return Err(parser.error("expected end of expression"));
    }
    Ok(result)
}

impl<'a> Parser<'a> {
    fn peek(&self) -> &'a str {
        self.tokens[self.index].1
    }

    fn error(&self, message: &str) -> ParseError {
        ParseError::new(self.tokens[self.index].0, message)
    }

    fn take(&mut self) -> &'a str {
        let token = self.peek();
        if !token.is_empty() {
            self.index += 1;
        }
        token
    }

    fn expect(&mut self, token: &str) -> Result<(), ParseError> {
        if self.peek() != token {
            return Err(self.error(&format!("expected '{token}'")));
        }
        self.take();
        Ok(())
    }

    fn expr(&mut self, min: u8, depth: usize) -> Result<Expr, ParseError> {
        if depth >= MAX_DEPTH {
            return Err(self.error("expression nesting exceeds 48"));
        }
        let offset = self.tokens[self.index].0;
        let atom = self.take();
        let kind = match atom {
            "true" | "false" => Kind::Bool(atom == "true"),
            "(" => {
                let grouped = self.expr(0, depth + 1)?;
                self.expect(")")?;
                return self.infix(grouped, min, depth);
            }
            "if" => {
                let cond = self.expr(0, depth + 1)?;
                self.expect("then")?;
                let yes = self.expr(0, depth + 1)?;
                self.expect("else")?;
                let no = self.expr(0, depth + 1)?;
                Kind::If(Box::new(cond), Box::new(yes), Box::new(no))
            }
            "let" => {
                let name = self.peek();
                if !binding(name) {
                    return Err(self.error("expected a non-reserved local name"));
                }
                self.take();
                self.expect("=")?;
                let value = self.expr(0, depth + 1)?;
                self.expect("in")?;
                let body = self.expr(0, depth + 1)?;
                Kind::Let(name.to_owned(), Box::new(value), Box::new(body))
            }
            "match" if self.starts_scrutinee() => {
                let value = self.expr(0, depth + 1)?;
                self.expect("{")?;
                let mut arms = Vec::new();
                if self.peek() != "}" {
                    loop {
                        let offset = self.tokens[self.index].0;
                        self.expect("#")?;
                        let case = self.peek();
                        if !identifier(case) {
                            return Err(self.error("expected a constructor ID"));
                        }
                        self.take();
                        self.expect("(")?;
                        let binding = if self.peek() == ")" {
                            None
                        } else {
                            let name = self.peek();
                            if !binding(name) {
                                return Err(self.error("expected a non-reserved pattern binding"));
                            }
                            self.take();
                            Some(name.to_string())
                        };
                        self.expect(")")?;
                        self.expect("=>")?;
                        let body = self.expr(0, depth + 1)?;
                        arms.push(Arm {
                            offset,
                            case: case.into(),
                            binding,
                            body,
                        });
                        if self.peek() != "," {
                            break;
                        }
                        self.take();
                    }
                }
                self.expect("}")?;
                Kind::Match(Box::new(value), arms)
            }
            "@" | "#" => {
                let name = self.peek();
                if !identifier(name) {
                    return Err(self.error("expected an entity ID after the sigil"));
                }
                self.take();
                self.expect("(")?;
                let mut args = vec![];
                if self.peek() != ")" {
                    loop {
                        args.push(self.expr(0, depth + 1)?);
                        if self.peek() != "," {
                            break;
                        }
                        self.take();
                    }
                }
                self.expect(")")?;
                if atom == "@" {
                    Kind::Call(name.to_owned(), args)
                } else {
                    Kind::Construct(name.to_owned(), args)
                }
            }
            "-" if self
                .peek()
                .as_bytes()
                .first()
                .is_some_and(u8::is_ascii_digit) =>
            {
                let text = format!("-{}", self.take());
                Kind::Int(
                    text.parse()
                        .map_err(|_| ParseError::new(offset, "literal outside signed i32 range"))?,
                )
            }
            "-" => {
                let value = self.expr(7, depth + 1)?;
                match value.kind {
                    Kind::Int(x) => Kind::Int(x.wrapping_neg()),
                    _ => Kind::Unary(Unary::Neg, Box::new(value)),
                }
            }
            "!" => Kind::Unary(Unary::Not, Box::new(self.expr(7, depth + 1)?)),
            s if s.as_bytes().first().is_some_and(u8::is_ascii_digit) => Kind::Int(
                s.parse()
                    .map_err(|_| ParseError::new(offset, "literal outside signed i32 range"))?,
            ),
            s if binding(s) || s == "result" => Kind::Var(s.to_owned()),
            _ => return Err(ParseError::new(offset, "expected expression")),
        };
        let expr = Expr::new(offset, kind)?;
        self.infix(expr, min, depth)
    }

    fn starts_scrutinee(&self) -> bool {
        // Keep legacy bindings called "match", including the subtraction "match - x".
        let next = self.peek();
        binding(next)
            || matches!(
                next,
                "(" | "#" | "@" | "if" | "let" | "result" | "true" | "false" | "!"
            )
            || next.as_bytes().first().is_some_and(u8::is_ascii_digit)
    }

    fn infix(&mut self, mut left: Expr, min: u8, depth: usize) -> Result<Expr, ParseError> {
        while let Some(op) = Op::from_token(self.peek()) {
            if op.precedence() < min {
                break;
            }
            let offset = self.tokens[self.index].0;
            self.take();
            let right = self.expr(op.precedence() + 1, depth + 1)?;
            left = Expr::new(offset, Kind::Binary(op, Box::new(left), Box::new(right)))?;
        }
        Ok(left)
    }
}

impl Expr {
    fn new(offset: usize, kind: Kind) -> Result<Self, ParseError> {
        let height = 1 + match &kind {
            Kind::If(a, b, c) => a.height.max(b.height).max(c.height),
            Kind::Let(_, a, b) | Kind::Binary(_, a, b) => a.height.max(b.height),
            Kind::Unary(_, a) => a.height,
            Kind::Call(_, args) | Kind::Construct(_, args) => {
                args.iter().map(|a| a.height).max().unwrap_or(0)
            }
            Kind::Match(v, arms) => v
                .height
                .max(arms.iter().map(|a| a.body.height).max().unwrap_or(0)),
            _ => 0,
        };
        if height > MAX_DEPTH {
            return Err(ParseError::new(offset, "expression tree exceeds 48 levels"));
        }
        Ok(Self {
            offset,
            kind,
            height,
        })
    }

    pub(super) fn render(&self, outer: u8) -> String {
        let (s, level) = match &self.kind {
            Kind::Bool(x) => (x.to_string(), 8),
            Kind::Int(x) => (x.to_string(), 8),
            Kind::Var(n) => (n.clone(), 8),
            Kind::Match(v, arms) => {
                let rows = arms
                    .iter()
                    .map(|arm| {
                        format!(
                            "#{}({}) => {}",
                            arm.case,
                            arm.binding.as_deref().unwrap_or(""),
                            arm.body.render(0)
                        )
                    })
                    .collect::<Vec<_>>()
                    .join(", ");
                let mut scrutinee = v.render(0);
                if scrutinee.starts_with('-') {
                    scrutinee = format!("({scrutinee})");
                }
                (format!("match {scrutinee} {{ {rows} }}"), 8)
            }
            Kind::Call(n, args) | Kind::Construct(n, args) => (
                format!(
                    "{}{n}({})",
                    if matches!(&self.kind, Kind::Call(..)) {
                        "@"
                    } else {
                        "#"
                    },
                    args.iter()
                        .map(|a| a.render(0))
                        .collect::<Vec<_>>()
                        .join(", ")
                ),
                8,
            ),
            Kind::Unary(op, a) => (
                format!(
                    "{}{}",
                    match op {
                        Unary::Not => "!",
                        Unary::Neg => "-",
                    },
                    a.render(7)
                ),
                7,
            ),
            Kind::Binary(op, a, b) => {
                let level = op.precedence();
                (
                    format!("{} {} {}", a.render(level), op.token(), b.render(level + 1)),
                    level,
                )
            }
            Kind::If(c, a, b) => (
                format!(
                    "if {} then {} else {}",
                    c.render(0),
                    a.render(0),
                    b.render(0)
                ),
                0,
            ),
            Kind::Let(n, a, b) => (format!("let {n} = {} in {}", a.render(0), b.render(0)), 0),
        };
        if level < outer { format!("({s})") } else { s }
    }
}
