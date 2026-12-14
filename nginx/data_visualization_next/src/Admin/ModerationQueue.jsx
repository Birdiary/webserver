import { useState, useEffect } from "react";
import { Box, Typography, Card, CardContent, CardActions, Button, CircularProgress, Alert } from "@mui/material";
import ReactPlayer from "react-player";
import requests from "../helpers/requests";
import { useAuth } from "../context/AuthContext";
import language from "../languages/languages";

function ModerationQueue(props) {
  const { user, token, loading: authLoading } = useAuth();
  const copy = language[props.language]?.moderation || language.en.moderation;
  const [movements, setMovements] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reviewState, setReviewState] = useState({ loading: false, movementId: null });
  const [feedback, setFeedback] = useState("");

  const loadQueue = () => {
    setLoading(true);
    requests.adminListModeration(token)
      .then((res) => {
        setMovements(Array.isArray(res.data) ? res.data : []);
        setError("");
      })
      .catch(() => setError(copy.loadError))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (user && user.isAdmin) {
      loadQueue();
    } else {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  const handleReview = async (movement, decision) => {
    try {
      setReviewState({ loading: true, movementId: movement.mov_id });
      await requests.adminReviewMovement(movement.station_id, movement.mov_id, decision, token);
      setFeedback(copy.reviewSuccess);
      loadQueue();
    } catch (e) {
      setFeedback(copy.reviewError);
    } finally {
      setReviewState({ loading: false, movementId: null });
    }
  };

  if (authLoading) {
    return <div className="page-loading">Loading...</div>;
  }

  if (!user || !user.isAdmin) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="warning">{copy.notAuthorized}</Alert>
      </Box>
    );
  }

  return (
    <Box sx={{ p: 3, maxWidth: 900, mx: "auto" }}>
      <Typography variant="h5" gutterBottom>{copy.title}</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>{copy.description}</Typography>
      {feedback ? <Alert severity="info" sx={{ mb: 2 }} onClose={() => setFeedback("")}>{feedback}</Alert> : null}
      {error ? <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert> : null}
      {loading ? <CircularProgress /> : null}
      {!loading && movements.length === 0 ? <Typography>{copy.empty}</Typography> : null}
      {movements.map((movement) => (
        <Card key={`${movement.station_id}_${movement.mov_id}`} sx={{ mb: 2 }}>
          <CardContent>
            {movement.video ? (
              <ReactPlayer src={movement.video} controls style={{ width: "100%", maxHeight: 400 }} />
            ) : null}
            <Typography variant="body2" sx={{ mt: 1 }}>
              {copy.station}: {movement.station_id}
            </Typography>
            <Typography variant="body2">
              {copy.nsfwScore}: {movement.moderation?.nsfwScore != null ? Number(movement.moderation.nsfwScore).toFixed(3) : "-"}
            </Typography>
            <Typography variant="body2">
              {copy.flaggedAt}: {movement.moderation?.flaggedAt || "-"}
            </Typography>
            <Typography variant="body2">
              {copy.reportedBy}: {movement.moderation?.reportedBy || copy.automatic}
            </Typography>
          </CardContent>
          <CardActions>
            <Button
              variant="contained"
              color="success"
              disabled={reviewState.loading && reviewState.movementId === movement.mov_id}
              onClick={() => handleReview(movement, "approved")}
            >
              {copy.approve}
            </Button>
            <Button
              variant="outlined"
              color="error"
              disabled={reviewState.loading && reviewState.movementId === movement.mov_id}
              onClick={() => handleReview(movement, "rejected")}
            >
              {copy.reject}
            </Button>
          </CardActions>
        </Card>
      ))}
    </Box>
  );
}

export default ModerationQueue;
