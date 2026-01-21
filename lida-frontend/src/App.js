import React, { useState, useEffect } from "react";
import "./App.css";

function App() {
  const [isLoggedIn, setIsLoggedIn] = useState(false);
  const [token, setToken] = useState(localStorage.getItem("token") || null);
  const [user, setUser] = useState(null);
  const [loginError, setLoginError] = useState(null);
  const [loginLoading, setLoginLoading] = useState(false);

  const [userId, setUserId] = useState("emp1");
  const [password, setPassword] = useState("test");

  const [prompt, setPrompt] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [charts, setCharts] = useState([]);
  const [queryInfo, setQueryInfo] = useState(null);

  const API_URL = "http://127.0.0.1:8000";

  useEffect(() => {
    if (token) {
      setIsLoggedIn(true);
      fetchUserProfile(token);
    }
  }, []);

  const fetchUserProfile = async (authToken) => {
    try {
      const res = await fetch(`${API_URL}/api/user/profile`, {
        method: "GET",
        headers: {
          "Authorization": `Bearer ${authToken}`,
          "Content-Type": "application/json",
        },
      });

      if (res.ok) {
        const data = await res.json();
        setUser(data.user);
      }
    } catch (err) {
      console.error("Failed to fetch profile:", err);
    }
  };
  const handleLogin = async (e) => {
    e.preventDefault();
    setLoginError(null);
    setLoginLoading(true);

    try {
      const res = await fetch(`${API_URL}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: userId, password }),
      });

      if (!res.ok) {
        const error = await res.json();
        setLoginError(error.detail || "Login failed");
        return;
      }

      const data = await res.json();
      const authToken = data.token;

      localStorage.setItem("token", authToken);
      setToken(authToken);
      setUser(data);
      setIsLoggedIn(true);
      setLoginError(null);
      setCharts([]);
      setPrompt("");
    } catch (err) {
      setLoginError(`Error: ${err.message}`);
    } finally {
      setLoginLoading(false);
    }
  };

  const handleLogout = () => {
    localStorage.removeItem("token");
    setToken(null);
    setUser(null);
    setIsLoggedIn(false);
    setCharts([]);
    setPrompt("");
    setError(null);
  };

  const runQuery = async () => {
    if (!prompt.trim()) {
      setError("Please enter a prompt");
      return;
    }

    if (!token) {
      setError("Please login first");
      return;
    }

    setLoading(true);
    setError(null);
    setCharts([]);
    setQueryInfo(null);

    try {
      const res = await fetch(`${API_URL}/query`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": `Bearer ${token}`,
        },
        body: JSON.stringify({ prompt }),
      });

      if (!res.ok) {
        const errorData = await res.json();
        setError(errorData.detail || "Failed to generate visualization");
        return;
      }
      const data = await res.json();
      console.log("Backend response:", data);

      setQueryInfo({
        query: data.query,
        rowCount: data.row_count,
        userId: data.user.id,
        userRole: data.user.role,
      });

      if (!data.charts || data.charts.length === 0) {
        setError("No charts returned");
        return;
      }

      const chartsWithFullUrl = data.charts.map((chart) => ({
        ...chart,
        url: `${API_URL}${chart.url}`,
      }));

      setCharts(chartsWithFullUrl);
    } catch (err) {
      setError(`Error: ${err.message}`);
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  const handleKeyPress = (e) => {
    if (e.key === "Enter" && !loading && !e.shiftKey) {
      runQuery();
    }
  };

  if (!isLoggedIn) {
    return (
      <div className="login-container">
        <div className="login-box">
          <h1>LIDA Visualization</h1>
          <p className="login-subtitle">Login to your account</p>

          <form onSubmit={handleLogin}>
            <div className="form-group">
              <label htmlFor="userId">User ID</label>
              <input
                id="userId"
                type="text"
                value={userId}
                onChange={(e) => setUserId(e.target.value)}
                placeholder="emp1, lead1, hod1, ceo1"
                disabled={loginLoading}
              />
            </div>

            <div className="form-group">
              <label htmlFor="password">Password</label>
              <input
                id="password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="test"
                disabled={loginLoading}
              />
            </div>

            {loginError && <div className="error">{loginError}</div>}

            <button type="submit" disabled={loginLoading} className="login-btn">
              {loginLoading ? "Logging in..." : "Login"}
            </button>
          </form>

          <div className="demo-users">
            <p className="demo-title">Demo Users:</p>
            <div className="user-buttons">
              <button
                onClick={() => {
                  setUserId("emp1");
                  setPassword("test");
                }}
                className="demo-btn"
              >
                Employee
              </button>
              <button
                onClick={() => {
                  setUserId("lead1");
                  setPassword("test");
                }}
                className="demo-btn"
              >
                Lead
              </button>
              <button
                onClick={() => {
                  setUserId("hod1");
                  setPassword("test");
                }}
                className="demo-btn"
              >
                HOD
              </button>
              <button
                onClick={() => {
                  setUserId("ceo1");
                  setPassword("test");
                }}
                className="demo-btn"
              >
                CEO
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className="container">
      <div className="navbar">
        <h1>LIDA Data Visualization</h1>
        <div className="user-info">
          <span className="user-badge">
            {user?.user_id} ({user?.user_role})
          </span>
          <button onClick={handleLogout} className="logout-btn">
            Logout
          </button>
        </div>
      </div>

      <div className="input-box">
        <textarea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyPress={handleKeyPress}
          rows="3"
          disabled={loading}
        />
        <button onClick={runQuery} disabled={loading}>
          {loading ? "Generating..." : "Generate"}
        </button>
      </div>

      {error && <div className="error">{error}</div>}

      {queryInfo && (
        <div className="query-info">
          <div className="info-item">
            <span className="label">Query:</span>
            <span className="value">{queryInfo.query}</span>
          </div>
          <div className="info-item">
            <span className="label">Rows:</span>
            <span className="value">{queryInfo.rowCount}</span>
          </div>
          <div className="info-item">
            <span className="label">Role:</span>
            <span className="value">{queryInfo.userRole}</span>
          </div>
        </div>
      )}

      {charts.length > 0 && (
        <div className="result">
          <h2>Generated Visualizations</h2>
          <div className="chart-grid">
            {charts.map((chart, index) => (
              <div key={index} className="chart-item">
                <h3>{chart.title}</h3>
                <img
                  src={chart.url}
                  alt={chart.title}
                  onError={(e) => {
                    console.error("Image failed to load from URL:", chart.url);
                    setError(`Failed to load image from: ${chart.url}`);
                  }}
                  onLoad={() => console.log("Image loaded successfully")}
                />
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export default App;