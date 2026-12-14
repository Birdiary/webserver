import * as React from 'react';
import Table from '@mui/material/Table';
import TableBody from '@mui/material/TableBody';
import TableCell from '@mui/material/TableCell';
import TableContainer from '@mui/material/TableContainer';
import TableHead from '@mui/material/TableHead';
import TableRow from '@mui/material/TableRow';
import Paper from '@mui/material/Paper';
import { Button, Checkbox } from '@mui/material';
import language from '../../languages/languages';
import VerifiedIcon from '@mui/icons-material/Verified';
import Chip from '@mui/material/Chip';
import Box from '@mui/material/Box';
import labels from '../../helpers/labels';

// latinName -> germanName, built once from the validation options.
const GERMAN_NAMES = Object.values(labels.validationOptions || {}).reduce((acc, entry) => {
  if (entry && entry.latinName && entry.germanName && !acc[entry.latinName]) {
    acc[entry.latinName] = entry.germanName;
  }
  return acc;
}, {});

// Sorted validation summary entries, most votes first.
export function sortedValidationVotes(validation) {
  const summary = validation && validation.summary;
  if (!summary || typeof summary !== 'object') {
    return [];
  }
  return Object.values(summary)
    .filter((entry) => entry && entry.latinName)
    .sort((a, b) => (b.amount || 0) - (a.amount || 0));
}


export default function BasicTable(props) {
  const [rows, setRows] = React.useState([]);
  const lang = language[props.language] || language.en;
  const tableCopy = lang.table || language.en.table;
  const stationCopy = lang.stations || language.en.stations;

  React.useEffect(() => {
    const birdList = Array.isArray(props.birds) ? props.birds : [];
    const limited = [];
    for (let i = 0; i < birdList.length && i < 3; i += 1) {
      const entry = birdList[i];
      if (!entry || typeof entry.score !== 'number') {
        continue;
      }
      limited.push({
        name: entry.latinName || '',
        latinName: entry.latinName || '',
        prop: (entry.score * 100).toFixed(2),
        germanName: entry.germanName || ''
      });
    }
    setRows(limited);
  }, [props.birds]);

  const votes = sortedValidationVotes(props.validation);
  const validated = votes.length > 0 ? votes[0] : null;

  const displayName = (latinName) => {
    if (latinName === 'None') {
      return tableCopy.noBirdValidated;
    }
    if (latinName === 'human') {
      return tableCopy.humanLabel;
    }
    const germanName = GERMAN_NAMES[latinName];
    if (props.language === 'de' && germanName) {
      return `${germanName} (${latinName})`;
    }
    return latinName;
  };

  const voteLabel = (amount) => `${amount} ${amount === 1 ? tableCopy.vote : tableCopy.votes}`;

  const renderHumanValidation = () => {
    if (props.finished === 'pending') {
      return null;
    }
    if (!validated) {
      return (
        <Box sx={{ mb: 2 }}>
          <strong>{tableCopy.humanValidation}:</strong> <span style={{ opacity: 0.7 }}>{tableCopy.noHumanValidation}</span>
        </Box>
      );
    }
    const birdList = Array.isArray(props.birds) ? props.birds : [];
    const aiTop = birdList.length > 0 && birdList[0] ? birdList[0].latinName : 'None';
    const agrees = aiTop === validated.latinName;
    const others = votes.slice(1);
    return (
      <Box
        sx={{
          mb: 2,
          p: 1.5,
          border: 2,
          borderColor: agrees ? 'success.main' : 'warning.main',
          borderRadius: 1,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
          <VerifiedIcon color={agrees ? 'success' : 'warning'} />
          <strong>{tableCopy.humanValidation}:</strong>
          <span style={{ fontSize: '1.1em' }}>{displayName(validated.latinName)}</span>
          <span style={{ opacity: 0.7 }}>({voteLabel(validated.amount || 0)})</span>
        </div>
        <Chip
          size="small"
          color={agrees ? 'success' : 'warning'}
          label={agrees ? tableCopy.matchesAI : tableCopy.differsFromAI}
          sx={{ mt: 1 }}
        />
        {others.length > 0 ? (
          <div style={{ marginTop: '6px', fontSize: '0.9em', opacity: 0.8 }}>
            {tableCopy.otherVotes}: {others.map((entry) => `${displayName(entry.latinName)} (${voteLabel(entry.amount || 0)})`).join(', ')}
          </div>
        ) : null}
      </Box>
    );
  };

  const renderTable = () => {
    if (rows.length === 0 && props.finished === 'pending') {
      return (
        <div>
          <p>
            {stationCopy.wait1} {stationCopy.wait2}
          </p>
          <Button
            variant="contained"
            onClick={() => props.getStation && props.getStation()}
            style={{ float: 'right', margin: '15px' }}
          >
            Refresh
          </Button>
        </div>
      );
    }

    if (rows.length === 0) {
      return <p>{tableCopy.noBird}</p>;
    }

    return (
      <TableContainer component={Paper}>
        <Table aria-label="simple table" style={{ maxWidth: '100%', tableLayout: 'fixed' }}>
          <TableHead>
            <TableRow>
              <TableCell>{tableCopy.species}</TableCell>
              <TableCell>{tableCopy.name}</TableCell>
              <TableCell align="right">{tableCopy.propability}</TableCell>
              <TableCell>{tableCopy.validation}</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row, index) => (
              <TableRow key={row.latinName || row.name || index} sx={{ '&:last-child td, &:last-child th': { border: 0 } }}>
                <TableCell component="th" scope="row">
                  <span style={{ display: 'flex' }}>
                    {row.name} {validated && row.latinName === validated.latinName ? <VerifiedIcon color="success" /> : null}
                  </span>
                </TableCell>
                {row.germanName ? (
                  <TableCell>
                    <a href={`https://www.nabu.de/tiere-und-pflanzen/voegel/portraets/${row.germanName}`} target="_blank" rel="noreferrer">
                      {row.germanName}
                    </a>
                  </TableCell>
                ) : (
                  <TableCell />
                )}
                <TableCell align="right">{row.prop}</TableCell>
                <TableCell padding="checkbox">
                  <Checkbox checked={row.name === props.bird} onChange={() => props.setBird && props.setBird(row.name)} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    );
  };

  return (
    <div>
      {renderHumanValidation()}
      {renderTable()}
    </div>
  );
}