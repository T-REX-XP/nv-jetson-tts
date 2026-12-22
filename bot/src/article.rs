use anyhow::{bail, Context, Result};
use dom_smoothie::{Config, Readability, TextMode};
use encoding_rs::{Encoding, UTF_8};
use reqwest::{header, redirect, Client, Url};
use std::{
    net::{IpAddr, SocketAddr},
    time::Duration,
};
use tokio::{net::lookup_host, time::timeout};

const MAX_PAGE_BYTES: usize = 3 * 1024 * 1024;
const MAX_REDIRECTS: usize = 4;

pub fn looks_like_url(text: &str) -> bool {
    let text = text.trim();
    let lower = text.to_ascii_lowercase();
    !text.chars().any(char::is_whitespace)
        && (lower.starts_with("https://")
            || lower.starts_with("http://")
            || lower.starts_with("www."))
}

fn parse_url(input: &str) -> Result<Url> {
    let input = input.trim();
    if input.len() > 4096 || input.chars().any(char::is_whitespace) {
        bail!("Send one public web link at a time.");
    }
    let url = if !input.contains("://") && input.contains('.') {
        Url::parse(&format!("https://{input}"))
    } else {
        Url::parse(input)
    }
    .context("Enter a complete HTTP or HTTPS web link.")?;
    Ok(url)
}

// Limit the public bot's fetcher to globally routable addresses, including after redirects.
fn public_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(ip) => {
            let [a, b, c, _] = ip.octets();
            !ip.is_private()
                && !ip.is_loopback()
                && !ip.is_link_local()
                && !ip.is_documentation()
                && a != 0
                && a < 224
                && !(a == 100 && (64..=127).contains(&b))
                && !(a == 192 && b == 0 && c == 0)
                && !(a == 192 && b == 88 && c == 99)
                && !(a == 198 && (b == 18 || b == 19))
        }
        IpAddr::V6(ip) => {
            let [a, b, ..] = ip.segments();
            (0x2000..=0x3fff).contains(&a)
                && !(a == 0x2001 && (b <= 0x01ff || b == 0x0db8))
                && a != 0x2002
                && a != 0x3fff
        }
    }
}

pub(crate) async fn client_for(url: &mut Url) -> Result<Client> {
    let expected_port = match url.scheme() {
        "https" => 443,
        "http" => 80,
        _ => bail!("Only public HTTP and HTTPS web links are supported."),
    };
    if !url.username().is_empty()
        || url.password().is_some()
        || url.port_or_known_default() != Some(expected_port)
    {
        bail!("Use a public web link without login details or a custom port.");
    }
    url.set_fragment(None);
    let mut builder = Client::builder()
        .no_proxy()
        .redirect(redirect::Policy::none())
        .connect_timeout(Duration::from_secs(5))
        .timeout(Duration::from_secs(10))
        .user_agent("Mozilla/5.0 (compatible; JetsonTTS/1.0; article reader)");
    if let Some(domain) = url.domain() {
        let domain = domain.trim_end_matches('.').to_owned();
        if !domain.contains('.') {
            bail!("Only public web links are supported.");
        }
        url.set_host(Some(&domain))
            .context("Invalid website hostname.")?;
        let addresses: Vec<SocketAddr> = lookup_host((domain.as_str(), expected_port))
            .await
            .context("Could not find the website.")?
            .collect();
        if addresses.is_empty() || addresses.iter().any(|addr| !public_ip(addr.ip())) {
            bail!("Only public web links are supported.");
        }
        // Connect to the checked addresses while preserving the original host and TLS verification.
        builder = builder.resolve_to_addrs(&domain, &addresses);
    } else {
        let host = url.host_str().context("The web link has no hostname.")?;
        let ip: IpAddr = host
            .trim_matches(['[', ']'])
            .parse()
            .context("Invalid website address.")?;
        if !public_ip(ip) {
            bail!("Only public web links are supported.");
        }
    }
    Ok(builder.build()?)
}

struct Page {
    url: Url,
    content_type: String,
    bytes: Vec<u8>,
}

async fn download(mut url: Url) -> Result<Page> {
    for hop in 0..=MAX_REDIRECTS {
        let client = client_for(&mut url).await?;
        let mut response = client
            .get(url.clone())
            .header(
                header::ACCEPT,
                "text/html, application/xhtml+xml, text/plain;q=0.9",
            )
            .header(header::ACCEPT_ENCODING, "identity")
            .send()
            .await
            .map_err(reqwest::Error::without_url)
            .context("The website could not be reached.")?;
        if response.status().is_redirection() {
            if hop == MAX_REDIRECTS {
                bail!("The website redirected too many times.");
            }
            let location = response
                .headers()
                .get(header::LOCATION)
                .context("The website returned an invalid redirect.")?
                .to_str()?;
            url = url
                .join(location)
                .context("The website returned an invalid redirect.")?;
            continue;
        }
        if !response.status().is_success() {
            bail!(
                "The website returned HTTP {}. Try pasting the article text instead.",
                response.status().as_u16()
            );
        }
        let content_type = response
            .headers()
            .get(header::CONTENT_TYPE)
            .and_then(|v| v.to_str().ok())
            .unwrap_or("")
            .to_owned();
        let media_type = content_type
            .split(';')
            .next()
            .unwrap_or("")
            .trim()
            .to_ascii_lowercase();
        if !matches!(
            media_type.as_str(),
            "text/html" | "application/xhtml+xml" | "text/plain"
        ) {
            bail!("This link does not point to an HTML article or plain-text page.");
        }
        if response
            .content_length()
            .is_some_and(|len| len > MAX_PAGE_BYTES as u64)
        {
            bail!("The webpage is too large to process.");
        }
        let mut bytes = Vec::new();
        while let Some(chunk) = response
            .chunk()
            .await
            .map_err(reqwest::Error::without_url)?
        {
            if chunk.len() > MAX_PAGE_BYTES - bytes.len() {
                bail!("The webpage is too large to process.");
            }
            bytes.extend_from_slice(&chunk);
        }
        return Ok(Page {
            url,
            content_type,
            bytes,
        });
    }
    bail!("The website redirected too many times.")
}

fn normalize(text: &str) -> String {
    text.lines()
        .map(|line| line.split_whitespace().collect::<Vec<_>>().join(" "))
        .filter(|line| !line.is_empty())
        .collect::<Vec<_>>()
        .join("\n\n")
}

fn decode(page: &Page) -> String {
    let charset = page.content_type.split(';').skip(1).find_map(|part| {
        let (key, value) = part.trim().split_once('=')?;
        if !key.trim().eq_ignore_ascii_case("charset") {
            return None;
        }
        Encoding::for_label(value.trim().trim_matches(['\'', '"']).as_bytes())
    });
    let encoding = Encoding::for_bom(&page.bytes)
        .map(|(encoding, _)| encoding)
        .or(charset)
        .unwrap_or(UTF_8);
    encoding.decode(&page.bytes).0.into_owned()
}

fn extract(page: Page) -> Result<String> {
    let html = decode(&page);
    if page
        .content_type
        .split(';')
        .next()
        .unwrap_or("")
        .trim()
        .eq_ignore_ascii_case("text/plain")
    {
        let text = normalize(&html);
        if text.is_empty() {
            bail!("The linked page contains no text.");
        }
        return Ok(text);
    }
    let config = Config {
        text_mode: TextMode::Formatted,
        max_elements_to_parse: 40_000,
        ..Default::default()
    };
    let mut reader = Readability::new(html.as_str(), Some(page.url.as_str()), Some(config))
        .map_err(|_| anyhow::anyhow!("The webpage could not be parsed."))?;
    // Explicit article-body markup is stronger evidence than link-density heuristics. The
    // Korrespondent template has an unmarked body with linked paragraphs that Readability can drop.
    let is_korrespondent = page
        .url
        .domain()
        .is_some_and(|host| host == "korrespondent.net" || host.ends_with(".korrespondent.net"));
    let selector = if is_korrespondent {
        ".post-item__text, [itemprop='articleBody']"
    } else {
        "[itemprop='articleBody']"
    };
    let structured = {
        let selection = reader.doc.select_single(selector);
        if selection.exists() {
            if reader.doc.select("*").length() > reader.config.max_elements_to_parse {
                bail!("The webpage contains too many elements to process.");
            }
            selection
                .select("script,style,noscript,iframe,nav,footer,[hidden],[aria-hidden='true']")
                .remove();
            if is_korrespondent {
                selection
                    .select("p:has(a[href*='t.me/']):has(a[href*='whatsapp.com/'])")
                    .remove();
            }
        }
        normalize(selection.formatted_text().as_ref())
    };
    let (title, body) = if structured.chars().filter(|ch| ch.is_alphabetic()).count() >= 30 {
        let title = reader
            .doc
            .select_single("meta[property='og:title']")
            .attr("content")
            .unwrap_or_else(|| reader.get_article_title());
        (normalize(title.as_ref()), structured)
    } else {
        let article = reader.parse().map_err(|_| {
            anyhow::anyhow!("Could not find the article body. Try pasting the text instead.")
        })?;
        (
            normalize(&article.title),
            normalize(article.text_content.as_ref()),
        )
    };
    if body.chars().filter(|ch| ch.is_alphabetic()).count() < 30 {
        bail!("Could not find enough article text. Try pasting the text instead.");
    }
    if title.is_empty() || body.starts_with(&title) {
        return Ok(body);
    }
    Ok(format!("{title}\n\n{body}"))
}

pub async fn read(input: &str) -> Result<String> {
    let url = parse_url(input)?;
    let page = timeout(Duration::from_secs(20), download(url))
        .await
        .context("The website took too long to respond.")??;
    tokio::task::spawn_blocking(move || extract(page)).await?
}
