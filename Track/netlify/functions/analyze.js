import { GoogleGenAI } from '@google/genai';

export default async (req) => {
  if (req.method !== 'POST') {
    return new Response('Method Not Allowed', { status: 405 });
  }

  try {
    const { subreddit = 'UMD' } = await req.json();

    // 1. Fetch Reddit Public JSON (No keys required)
    const redditUrl = `https://www.reddit.com/r/${subreddit}/top.json?t=month&limit=12`;
    const redditRes = await fetch(redditUrl, {
      headers: { 'User-Agent': 'Mozilla/5.0 (StudentInsightAgent/1.0)' }
    });

    if (!redditRes.ok) {
      return new Response(JSON.stringify({ error: `Could not fetch r/${subreddit}. Check spelling.` }), { status: 400 });
    }

    const redditData = await redditRes.json();
    const posts = redditData.data.children.map(child => ({
      title: child.data.title,
      score: child.data.score,
      snippet: child.data.selftext ? child.data.selftext.slice(0, 300) : '[Link/Media Post]',
      url: `https://reddit.com${child.data.permalink}`
    }));

    // 2. Initialize Gemini API Client
    const ai = new GoogleGenAI({ apiKey: process.env.GEMINI_API_KEY });

    const prompt = `
    Analyze these recent top posts from r/${subreddit}:
    ${JSON.stringify(posts, null, 2)}

    Your Goal:
    Extract the top 3-4 major issues or complaints faced by students.
    Format your output cleanly in Markdown:
    - Executive Summary
    - Key Pain Points (with severity: Critical, High, Medium)
    - Representative Context or Quotes from the data
    `;

    // 3. Call Gemini 2.5 Flash
    const response = await ai.models.generateContent({
      model: 'gemini-2.5-flash',
      contents: prompt,
      config: {
        systemInstruction: "You are an expert Higher Education Research Analyst. Synthesize forum data into actionable insights.",
        temperature: 0.2
      }
    });

    return new Response(JSON.stringify({
      subreddit,
      analysis: response.text,
      postCount: posts.length
    }), {
      headers: { 'Content-Type': 'application/json' },
      status: 200
    });

  } catch (error) {
    return new Response(JSON.stringify({ error: error.message }), { status: 500 });
  }
};

export const config = {
  path: '/api/analyze'
};